"""Conversation continue (1.24.0) : bouton « Continuer dans un fil » et panneau des propositions de mise à jour.

Les boutons sont persistants (``DynamicItem``) : ils marchent encore après un redémarrage. Le droit de valider est
vérifié ici à chaque clic, à partir des permissions Discord réelles (``is_bot_admin`` : administrateur, « gérer le
serveur » ou rôle d'administration du bot), puis de nouveau par le service : le bouton seul ne donne aucun droit.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import discord

from src.discord_bot.embeds import add_field, fit_embed, make_embed
from src.discord_bot.permissions import is_bot_admin
from src.services.conversation import CATEGORIES, ProposalView
from src.services import design
from src.services import text_limits as limits
from src.services.design import Tone
from src.services.meetings import Actor, MeetingError

if TYPE_CHECKING:
    from src.discord_bot.bot import SaeBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
THREAD_NAME_MAX = 90
STATUS_LABELS = {"pending": "⏳ en attente de validation", "clarify": "❓ précision demandée",
                 "approved": "✅ validée", "rejected": "❌ refusée", "echec": "⚠️ application incomplète"}
SHEET_LABELS = {"non_ecrite": "pas encore écrite dans le Google Sheet (écriture automatique : version 1.25.0)",
                "ecrite": "écrite dans le Google Sheet",
                "reportee_a_la_main": "présente dans le Google Sheet (reportée à la main)"}
THREAD_PERMISSIONS = ("view_channel", "create_public_threads", "send_messages_in_threads", "read_message_history")


def thread_link(guild_id: int | None, thread_id: int, message_id: int | None = None) -> str:
    if guild_id is None:
        return ""
    return f"https://discord.com/channels/{guild_id}/{thread_id}" + (f"/{message_id}" if message_id else "")


def missing_thread_permissions(channel: discord.abc.GuildChannel, me: discord.Member) -> list[str]:
    perms = channel.permissions_for(me)
    return [name for name in THREAD_PERMISSIONS if not getattr(perms, name, False)]


async def member_actor(bot: SaeBot, user: discord.abc.User, guild: discord.Guild | None) -> Actor:
    """Personne qui clique : administrateur vérifié sur le serveur (permissions réelles, membre relu si besoin)."""
    admin = False
    if guild is not None:
        member = guild.get_member(user.id)
        if member is None:
            try:
                member = await guild.fetch_member(user.id)
            except discord.HTTPException:
                member = None
        admin = member is not None and is_bot_admin(member, bot.settings.admin_role_name)
    return Actor(user.id, (getattr(user, "display_name", None) or user.name)[:100], admin, guild.id if guild else None)


# --- Continuer dans un fil ----------------------------------------------------------------------


def seed_from_embed(message: discord.Message | None) -> tuple[str, str]:
    """(question, réponse) d'une réponse de /ia : description « > question\\n\\nréponse » de l'embed."""
    if message is None or not message.embeds:
        return "", ""
    embed = message.embeds[0]
    text = embed.description or ""
    footer = embed.footer.text or "" if embed.footer else ""
    if footer.startswith("Demande : "):  # réponse de l'assistant de projet : question dans le pied
        return footer[len("Demande : "):].rsplit(" · ", 1)[0].strip(), text.strip()
    if text.startswith("> ") and "\n\n" in text:
        question, answer = text[2:].split("\n\n", 1)
        return question.replace("\\", "").strip(), answer.strip()
    return "", text.strip()


class ThreadButton(discord.ui.DynamicItem[discord.ui.Button], template=r"samae:aifil:(?P<user>\d+)"):
    def __init__(self, user_id: int) -> None:
        super().__init__(discord.ui.Button(label="Continuer dans un fil", emoji="💬", style=discord.ButtonStyle.primary,
                                           custom_id=f"samae:aifil:{user_id}"))
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["user"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        if bot.conversation is None:
            await interaction.response.send_message("La conversation dans un fil est désactivée (AI_THREADS_ENABLED).",
                                                    ephemeral=True)
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Seule la personne qui a posé la question peut ouvrir ce fil.",
                                                    ephemeral=True)
            return
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or guild is None or guild.id != bot.home_guild_id:
            await interaction.response.send_message("Un fil s'ouvre depuis un salon textuel du serveur de l'équipe.",
                                                    ephemeral=True)
            return
        missing = missing_thread_permissions(channel, guild.me)
        if missing:
            await interaction.response.send_message(
                f"Samae ne peut pas ouvrir de fil ici : permissions manquantes ({', '.join(missing)}).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        question, answer = seed_from_embed(interaction.message)
        name = design.escape_markdown(interaction.user.display_name)
        try:
            thread = await channel.create_thread(
                name=f"IA · {question or 'conversation'}"[:THREAD_NAME_MAX], type=discord.ChannelType.public_thread,
                auto_archive_duration=1440, reason="Conversation avec Samae",
            )
            conversation = bot.ai_conversations.open(thread.id, guild.id, interaction.user.id)
            bot.conversation.seed(conversation, interaction.user.display_name, question, answer)
            intro = (f"💬 Conversation ouverte par **{name}**. Écrivez normalement dans ce fil : Samae répond à chaque "
                     "message, sans `/ia`, en s'appuyant sur le suivi du projet.\n"
                     "Si vous annoncez une correction ou une décision, Samae prépare une **proposition** de mise à jour ; "
                     "un administrateur la valide ou la refuse. Ce fil est visible par l'équipe.")
            await thread.send(intro, allowed_mentions=NO_MENTIONS)
            if question or answer:
                embed = make_embed("🤖 Point de départ", limits.truncate(
                    f"> {design.escape_markdown(question)}\n\n{answer}" if question else answer, limits.EMBED_DESCRIPTION))
                await thread.send(embed=embed, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            log.warning("Ouverture d'un fil de conversation impossible", exc_info=True)
            await interaction.followup.send("Impossible d'ouvrir le fil (droits du salon ?).", ephemeral=True)
            return
        await interaction.followup.send(f"Suite dans le fil {thread.mention}.", ephemeral=True)


def add_thread_button(bot: SaeBot, interaction: discord.Interaction, view: discord.ui.View | None) -> discord.ui.View | None:
    """Ajoute « Continuer dans un fil » à une réponse de /ia quand c'est possible (sinon ``view`` inchangée)."""
    if bot.conversation is None or not isinstance(interaction.channel, discord.TextChannel) \
            or interaction.guild_id != bot.home_guild_id:
        return view
    view = view or discord.ui.View(timeout=None)
    view.add_item(ThreadButton(interaction.user.id))
    return view


# --- Propositions -------------------------------------------------------------------------------


def proposal_embed(view: ProposalView) -> discord.Embed:
    p = view.proposal
    tone = {"approved": Tone.SUCCESS, "rejected": Tone.FAILURE}.get(p.status, Tone.INFO)
    embed = make_embed(f"📝 Proposition de mise à jour #{p.id}", limits.truncate(
        f"**{CATEGORIES.get(p.category, p.category).capitalize()}** · {design.escape_markdown(p.summary or '')}",
        limits.EMBED_DESCRIPTION), tone=tone)
    add_field(embed, "Information actuelle", design.escape_markdown(p.current_text) or "(aucune trouvée dans le suivi)")
    add_field(embed, "Nouvelle information", design.escape_markdown(p.new_text))
    add_field(embed, "Modifications préparées", "\n".join(view.lines) or "(aucune)")
    add_field(embed, "Source", f"Message de **{design.escape_markdown(p.informant_name)}** "
              f"([lien]({thread_link(p.guild_id, p.thread_id, p.source_message_id)}))")
    state = STATUS_LABELS.get(p.status, p.status)
    if p.decider and p.status in ("approved", "rejected"):
        state += f" par {design.escape_markdown(p.decider)}"
    if p.decision_note:
        state += f"\n{design.escape_markdown(p.decision_note)}"
    if p.status == "approved":
        state += f"\nSuivi de Samae mis à jour ; {SHEET_LABELS.get(p.sheet_write, p.sheet_write)}."
    add_field(embed, "État", state)
    embed.set_footer(text=design.footer("proposition préparée par IA : rien n'est appliqué sans un administrateur"))
    return fit_embed(embed)


def proposal_view(proposal_id: int, status: str) -> discord.ui.View | None:
    if status not in ("pending", "clarify"):
        return None
    view = discord.ui.View(timeout=None)
    for op in ("ok", "no", "ask"):
        if op == "ask" and status == "clarify":
            continue
        view.add_item(ProposalButton(proposal_id, op))
    return view


class ReasonModal(discord.ui.Modal):
    def __init__(self, proposal_id: int, op: str) -> None:
        super().__init__(title=f"{'Refuser' if op == 'no' else 'Demander une précision'} · proposition #{proposal_id}")
        self.proposal_id, self.op = proposal_id, op
        self.text = discord.ui.TextInput(
            label="Motif (facultatif)" if op == "no" else "Question pour l'auteur", style=discord.TextStyle.paragraph,
            required=op == "ask", max_length=400,
        )
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        actor = await member_actor(bot, interaction.user, interaction.guild)
        try:
            if self.op == "no":
                proposal = bot.conversation.reject(self.proposal_id, actor, str(self.text.value or ""))
            else:
                proposal = bot.conversation.ask_clarification(self.proposal_id, actor, str(self.text.value))
        except MeetingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.edit_message(embed=proposal_embed(bot.conversation.describe(proposal)),
                                                view=proposal_view(proposal.id, proposal.status))
        if self.op == "ask" and isinstance(interaction.channel, discord.Thread):
            await interaction.channel.send(
                f"❓ {design.escape_markdown(actor.name)} demande une précision à **{design.escape_markdown(proposal.informant_name)}** "
                f"sur la proposition #{proposal.id} : {design.escape_markdown(str(self.text.value))}",
                allowed_mentions=NO_MENTIONS,
            )


class ProposalButton(discord.ui.DynamicItem[discord.ui.Button], template=r"samae:aiprop:(?P<id>\d+):(?P<op>ok|no|ask)"):
    LABELS = {"ok": ("Valider", "✅", discord.ButtonStyle.success),
              "no": ("Refuser", "✖️", discord.ButtonStyle.danger),
              "ask": ("Demander une précision", "❓", discord.ButtonStyle.secondary)}

    def __init__(self, proposal_id: int, op: str) -> None:
        label, emoji, style = self.LABELS[op]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"samae:aiprop:{proposal_id}:{op}"))
        self.proposal_id, self.op = proposal_id, op

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]), match["op"])

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        if bot.conversation is None:
            await interaction.response.send_message("Les propositions sont désactivées (AI_THREADS_ENABLED).", ephemeral=True)
            return
        actor = await member_actor(bot, interaction.user, interaction.guild)
        if not actor.is_admin:  # contrôle d'affichage ; le service revérifie
            await interaction.response.send_message("Seul un administrateur Discord valide ou refuse une proposition.",
                                                    ephemeral=True)
            return
        if self.op in ("no", "ask"):
            await interaction.response.send_modal(ReasonModal(self.proposal_id, self.op))
            return
        await interaction.response.defer()
        proposal = bot.conversation.memory.proposal(self.proposal_id)
        link = thread_link(proposal.guild_id, proposal.thread_id, proposal.source_message_id) if proposal else ""
        try:
            proposal = bot.conversation.approve(self.proposal_id, actor, thread_link=link)
        except MeetingError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        bot.record_admin_action(interaction, "proposition IA validée", f"#{proposal.id}", proposal.summary[:100])
        await interaction.edit_original_response(embed=proposal_embed(bot.conversation.describe(proposal)), view=None)
        if "Non appliquées" in proposal.decision_note:
            await interaction.followup.send(f"⚠️ Proposition validée mais appliquée en partie : {proposal.decision_note}",
                                            allowed_mentions=NO_MENTIONS)
            return
        await interaction.followup.send(
            "✅ Proposition validée. Le suivi de Samae est à jour ; l'ancienne décision est conservée comme remplacée. "
            "⚠️ Elle n'est **pas encore écrite dans le Google Sheet** (écriture automatique prévue en 1.25.0) : "
            "reportez-la à la main d'ici là, Samae la reconnaîtra à la prochaine synchronisation.",
            allowed_mentions=NO_MENTIONS,
        )

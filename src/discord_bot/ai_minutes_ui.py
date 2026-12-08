"""Comptes rendus IA (1.20.0), côté Discord : brouillon en message privé, boutons Valider / Corriger / Rejeter,
publication après validation seulement.

Les règles (qui peut relire, transitions) sont dans ``services.meeting_minutes`` ; ici on identifie la
personne, on appelle le service et on répond. Les boutons sont persistants (``DynamicItem``) : ils
fonctionnent encore après un redémarrage de Samae. Aucune mention ne notifie personne.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from typing import TYPE_CHECKING

import discord

from src.discord_bot.permissions import is_bot_admin
from src.services.meetings import Actor, MeetingError

if TYPE_CHECKING:
    from src.discord_bot.bot import SaeBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
MESSAGE_MAX = 1900
CORRECTION_MAX = 4000

DRAFT_INTRO = (
    "📝 **Brouillon de compte rendu IA** de la réunion #{id} « {title} » (vous en êtes {role}).\n"
    "Rédigé par l'IA locale de Samae à partir de la transcription ; chaque élément cite la transcription. "
    "Rien n'est publié tant que vous ne l'avez pas validé. Le texte complet est en pièce jointe."
)


def split_text(text: str, size: int = MESSAGE_MAX) -> list[str]:
    """Découpe aux fins de ligne en messages de ``size`` caractères au plus."""
    parts, current = [], ""
    for line in text.splitlines():
        while len(line) > size:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:size])
            line = line[size:]
        if len(current) + len(line) + 1 > size:
            parts.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts


async def _actor(bot: SaeBot, user: discord.abc.User, guild_id: int | None) -> Actor:
    """Personne qui clique (souvent en message privé) : administrateur du bot vérifié sur le serveur de la réunion."""
    admin = False
    guild = bot.get_guild(guild_id) if guild_id else None
    if guild is not None:
        member = guild.get_member(user.id)
        if member is None:
            try:
                member = await guild.fetch_member(user.id)
            except discord.HTTPException:
                member = None
        admin = member is not None and is_bot_admin(member, bot.settings.admin_role_name)
    return Actor(user.id, (getattr(user, "display_name", None) or user.name)[:100], admin, guild_id)


class MinutesButton(discord.ui.DynamicItem[discord.ui.Button], template=r"samae:aimin:(?P<id>\d+):(?P<op>ok|edit|no)"):
    LABELS = {"ok": ("Valider et publier", "✅", discord.ButtonStyle.success),
              "edit": ("Corriger", "✏️", discord.ButtonStyle.primary),
              "no": ("Rejeter", "🗑️", discord.ButtonStyle.danger)}

    def __init__(self, minutes_id: int, op: str) -> None:
        label, emoji, style = self.LABELS[op]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"samae:aimin:{minutes_id}:{op}"))
        self.minutes_id = minutes_id
        self.op = op

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]), match["op"])

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        minutes = bot.ai_minutes_repo.get(self.minutes_id)
        if minutes is None:
            await interaction.response.send_message("Ce compte rendu IA n'existe plus.", ephemeral=True)
            return
        guild_id = bot.meetings.get(minutes.meeting_id).meeting.guild_id
        actor = await _actor(bot, interaction.user, guild_id)
        if self.op == "edit":
            await interaction.response.send_modal(CorrectionModal(self.minutes_id, minutes.text, actor))
            return
        if self.op == "no":
            await interaction.response.send_modal(RejectModal(self.minutes_id, actor))
            return
        try:
            bot.meeting_minutes.validate(self.minutes_id, actor)
        except MeetingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(await publish(bot, self.minutes_id), ephemeral=True)


class CorrectionModal(discord.ui.Modal, title="Corriger le compte rendu IA"):
    def __init__(self, minutes_id: int, text: str, actor: Actor) -> None:
        super().__init__(timeout=1800)
        self.minutes_id = minutes_id
        self.actor = actor
        note = " (texte coupé à 4000 caractères : complétez-le)" if len(text) > CORRECTION_MAX else ""
        self.body = discord.ui.TextInput(label=f"Texte final{note}"[:45], style=discord.TextStyle.paragraph,
                                         default=text[:CORRECTION_MAX], max_length=CORRECTION_MAX)
        self.add_item(self.body)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        try:
            bot.meeting_minutes.correct(self.minutes_id, self.actor, str(self.body.value))
        except MeetingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message("✏️ Correction enregistrée et validée. " + await publish(bot, self.minutes_id),
                                                ephemeral=True)


class RejectModal(discord.ui.Modal, title="Rejeter le compte rendu IA"):
    reason = discord.ui.TextInput(label="Motif (facultatif)", required=False, max_length=300)

    def __init__(self, minutes_id: int, actor: Actor) -> None:
        super().__init__(timeout=900)
        self.minutes_id = minutes_id
        self.actor = actor

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: SaeBot = interaction.client  # type: ignore[assignment]
        try:
            bot.meeting_minutes.reject(self.minutes_id, self.actor, str(self.reason.value or ""))
        except MeetingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message("🗑️ Brouillon rejeté : rien n'a été publié.", ephemeral=True)


def review_view(minutes_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for op in ("ok", "edit", "no"):
        view.add_item(MinutesButton(minutes_id, op))
    return view


async def deliver_draft(bot: SaeBot, minutes_id: int) -> bool:
    """Envoie le brouillon au responsable de la réunion en message privé (une seule fois)."""
    minutes = bot.ai_minutes_repo.get(minutes_id)
    if minutes is None or minutes.status != "draft" or not bot.ai_minutes_repo.claim_dm(minutes_id):
        return False
    detail = bot.meetings.get(minutes.meeting_id)
    m = detail.meeting
    intro = DRAFT_INTRO.format(id=m.id, title=discord.utils.escape_markdown(m.title), role="le responsable")
    try:
        user = bot.get_user(m.leader_id) or await bot.fetch_user(m.leader_id)
        file = discord.File(io.BytesIO(minutes.draft_markdown.encode("utf-8")), filename=f"compte-rendu-ia-reunion-{m.id}.md")
        await user.send(intro, file=file, allowed_mentions=NO_MENTIONS)
        for part in split_text(minutes.draft_markdown)[:3]:  # aperçu lisible sur téléphone
            await user.send(part, allowed_mentions=NO_MENTIONS)
        await user.send("Que faire de ce brouillon ?", view=review_view(minutes_id), allowed_mentions=NO_MENTIONS)
    except discord.HTTPException as exc:
        log.info("Brouillon IA %s non envoyé en message privé au responsable (%s)", minutes_id,
                 getattr(exc, "status", type(exc).__name__))
        return False
    log.info("Brouillon IA %s envoyé au responsable de la réunion %s", minutes_id, m.id)
    return True


async def deliver_pending_drafts(bot: SaeBot) -> None:
    """Au démarrage : brouillons créés mais jamais envoyés (Samae arrêté juste après le calcul)."""
    await bot.wait_until_ready()
    for minutes in bot.ai_minutes_repo.undelivered_drafts():
        try:
            await deliver_draft(bot, minutes.id)
        except Exception:
            log.exception("Brouillon IA %s : envoi impossible", minutes.id)
        await asyncio.sleep(1)


async def publish(bot: SaeBot, minutes_id: int) -> str:
    """Publie un compte rendu **validé** dans le salon du compte rendu officiel. Renvoie un message pour la personne."""
    ready = bot.meeting_minutes.publishable(minutes_id)
    if ready is None:
        return "Ce compte rendu n'est pas (ou plus) prêt à être publié."
    minutes, detail = ready
    m = detail.meeting
    channel_id = m.report_channel_id or m.channel_id
    channel = bot.get_channel(channel_id) if channel_id else None
    if channel is None:
        return ("Compte rendu validé, mais aucun salon de compte rendu n'est connu pour cette réunion : "
                "il reste enregistré et consultable par /ia action:reunion.")
    header = (f"🤖 **Compte rendu IA de la réunion #{m.id}**, validé par "
              f"{discord.utils.escape_markdown(minutes.reviewed_by_name or '?')}"
              f"{' (corrigé)' if minutes.corrected else ''}. Le compte rendu officiel ci-dessus reste la référence.")
    ids = []
    try:
        for part in [header, *split_text(minutes.text)]:
            message = await channel.send(part, allowed_mentions=NO_MENTIONS)
            ids.append(message.id)
    except discord.HTTPException as exc:
        log.warning("Compte rendu IA %s : publication incomplète (%s)", minutes_id, getattr(exc, "status", type(exc).__name__))
        return "Compte rendu validé, mais la publication a échoué (droits du salon ?) : réessayez plus tard."
    bot.ai_minutes_repo.mark_published(minutes_id, channel.id, ids)
    return f"✅ Compte rendu validé et publié dans <#{channel.id}>."

"""Commande /ia : une seule option ``demande`` (1.20.0) ; l'IA locale range la demande (src/services/ai_intent.py).

Catégories : question (documents), projet (état du projet, comme /samae), bilan (GitLab), relecture (MR),
reunion (réunions passées) et discuter (fil). Une demande faite dans un fil de discussion /ia la continue.

Ouvertes à tous les membres. Désactivées proprement si AI_PROVIDER=none ; /ia (relecture) demande en plus
l'API GitLab en lecture seule. Depuis 1.20.0 (IA locale) :

* ``discuter`` : conversation dans un fil Discord ouvert par Samae ; historique de 10 messages, oublié après
  AI_CONVERSATION_DAYS jours d'inactivité ; réponse affichée progressivement (message modifié toutes les 3 s) ;
* ``reunion`` : questions sur les réunions passées, à partir des comptes rendus officiels et des comptes rendus
  IA validés seulement (jamais des transcriptions brutes), toujours avec le modèle local.
"""

from __future__ import annotations

import datetime as dt
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from src.ai import AIError
from src.discord_bot.bot import SaeBot, require_team_space, send_error
from src.discord_bot.conversation_ui import add_thread_button, proposal_embed, proposal_view
from src.discord_bot.embeds import ai_answer_embed
from src.discord_bot.permissions import is_bot_admin
from src.gitlab.api import GitLabAPIError
from src.services.ai_assistant import AIAssistant, AssistantAnswer, QuotaExceeded
from src.services.meetings import Actor
from src.services.ai_intent import Intent, classify
from src.services.history import PERIOD_LABELS, compute_stats, period_start
from src.services.meeting_minutes import meeting_sources

log = logging.getLogger(__name__)

STREAM_EDIT_SECONDS = 3.0
THREAD_NAME_MAX = 90


class AICog(commands.Cog):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Espace d'équipe : utilisable seulement sur le serveur principal (voir /setup serveur-principal)."""
        return require_team_space(interaction)

    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot

    async def _assistant(self, interaction: discord.Interaction) -> AIAssistant | None:
        """L'assistant si l'IA est active et la demande autorisée ; sinon répond à l'utilisateur."""
        assistant = self.bot.assistant
        if assistant is None:
            reason = (
                "la configuration de l'IA est invalide (voir `/etat`)"
                if self.bot.settings.ai_config_error
                else "AI_PROVIDER=none dans la configuration du bot"
            )
            await send_error(interaction, f"L'IA est désactivée : {reason}.", title="IA indisponible", tone="warning")
            return None
        try:
            assistant.check_allowed(interaction.user.id)
        except QuotaExceeded as exc:
            await send_error(interaction, str(exc), title="Demande refusée", tone="warning")
            return None
        return assistant

    async def _reply_error(self, interaction: discord.Interaction, exc: Exception) -> None:
        await send_error(interaction, str(exc), title="L'IA n'a pas pu répondre", tone="warning")

    @app_commands.command(name="ia", description="Demandez ce que vous voulez à l'IA : Samae comprend s'il s'agit du projet, de GitLab, d'une réunion…")
    @app_commands.guild_only()
    @app_commands.describe(demande="Votre demande, en une phrase (500 caractères au plus)")
    async def ia(self, interaction: discord.Interaction, demande: app_commands.Range[str, 3, 500]) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        channel = getattr(interaction, "channel", None)
        if isinstance(channel, discord.Thread) and self.bot.ai_conversations.by_thread(
                channel.id, active_days=self.bot.settings.ai_conversation_days) is not None:
            await self.discuss(interaction, demande)  # suite d'une discussion : réponse immédiate, sans classement
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        router = getattr(assistant, "router", None)
        # Classement par le modèle LOCAL seulement (« fake » pour les tests) ; sinon règles de secours.
        classifier = (router.local or router.fake) if router is not None else None
        intent = await classify(demande, classifier, getattr(assistant, "gate", None))
        log.info("/ia : demande classée « %s »%s", intent.category, " par l'IA" if intent.by_ai else " par les règles")
        await self.dispatch(interaction, demande, intent)

    async def dispatch(self, interaction: discord.Interaction, demande: str, intent: Intent) -> None:
        """Exécute la catégorie choisie (interaction déjà différée)."""
        note = f"🧭 Compris comme : **{intent.label}**."
        if intent.category == "relecture" and intent.mr is None:
            await send_error(interaction, "Pour relire une merge request, donnez son numéro, par exemple « relis la MR !12 ».",
                             title="Numéro de merge request manquant", tone="warning")
            return
        if intent.category == "discuter":
            await self.discuss(interaction, demande)
            return
        if intent.category == "projet":
            assistant_cog = self.bot.get_cog("AssistantCog")
            if assistant_cog is not None:
                await assistant_cog.respond(interaction, demande, note=note)
                return
            intent = Intent("question")
        handlers = {
            "question": lambda: self.ask(interaction, demande, note=note),
            "bilan": lambda: self.summary(interaction, intent.period, note=note),
            "relecture": lambda: self.review(interaction, intent.mr, note=note),
            "reunion": lambda: self.meeting(interaction, demande, note=note),
        }
        await handlers[intent.category]()

    @staticmethod
    async def _defer(interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)

    async def ask(self, interaction: discord.Interaction, question: str, *, note: str | None = None) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        await self._defer(interaction)
        passages = self.bot.knowledge_passages(question, interaction.user.id)
        try:
            answer = await assistant.ask(interaction.user.id, question, passages)
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        kwargs = {"embed": ai_answer_embed(answer, title="Réponse", subject=question), "ephemeral": True}
        view = add_thread_button(self.bot, interaction, None)  # 1.24.0 : « Continuer dans un fil »
        if view is not None:
            kwargs["view"] = view
        await interaction.followup.send(note, **kwargs)

    async def summary(self, interaction: discord.Interaction, periode: str | None = None, *, note: str | None = None) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        period = periode if periode in PERIOD_LABELS else "7j"
        await self._defer(interaction)
        since = period_start(period, dt.datetime.now(dt.UTC))
        records = self.bot.gitlab_events_repo.in_period(since)
        try:
            answer = await assistant.summarize(interaction.user.id, records, compute_stats(records, since), PERIOD_LABELS[period])
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        embed = ai_answer_embed(answer, title=f"Bilan GitLab : {PERIOD_LABELS[period]}")
        await interaction.followup.send(note, embed=embed, ephemeral=True)

    async def review(self, interaction: discord.Interaction, mr: int, *, note: str | None = None) -> None:
        if self.bot.gitlab_api is None:
            await send_error(
                interaction,
                "La relecture lit la merge request sur GitLab : il faut GITLAB_ACCESS_TOKEN (scope read_api) et "
                "GITLAB_PROJECT_ID dans la configuration du bot (voir docs/ai.md).",
                title="API GitLab non configurée",
                tone="warning",
            )
            return
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        await self._defer(interaction)
        try:
            info = await self.bot.gitlab_api.merge_request(mr)
            diffs = await self.bot.gitlab_api.merge_request_diffs(mr)
            answer = await assistant.review(interaction.user.id, info, diffs)
        except (GitLabAPIError, AIError) as exc:
            await self._reply_error(interaction, exc)
            return
        embed = ai_answer_embed(answer, title=f"Relecture de !{info.iid} · {info.title}", url=info.web_url)
        await interaction.followup.send(note, embed=embed, ephemeral=True)


    # --- IA locale (1.20.0) ------------------------------------------------------------------

    def _waiting(self, task: str) -> str:
        position = self.bot.assistant.queue_position(task) if self.bot.assistant else 0
        return "💭 Samae réfléchit…" + (f" (position {position + 1} dans la file de l'IA)" if position else "")

    async def discuss(self, interaction: discord.Interaction, question: str) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        repo = self.bot.ai_conversations
        days = self.bot.settings.ai_conversation_days
        channel = interaction.channel
        conversation = repo.by_thread(channel.id, active_days=days) if isinstance(channel, discord.Thread) else None
        if conversation is not None:
            await interaction.response.send_message(self._waiting("discuter"), allowed_mentions=discord.AllowedMentions.none())
            message = await interaction.original_response()
        elif isinstance(channel, discord.TextChannel):
            opening = f"💬 Discussion avec Samae ouverte par {discord.utils.escape_markdown(interaction.user.display_name)}."
            deferred = interaction.response.is_done()  # demande déjà classée (réponse éphémère différée)
            try:
                if deferred:
                    opener = await channel.send(opening, allowed_mentions=discord.AllowedMentions.none())
                else:
                    await interaction.response.send_message(opening, allowed_mentions=discord.AllowedMentions.none())
                    opener = await interaction.original_response()
                thread = await opener.create_thread(name=f"IA · {question}"[:THREAD_NAME_MAX], auto_archive_duration=1440)
            except discord.HTTPException:
                await interaction.followup.send("Impossible d'ouvrir un fil ici (droits du salon ?).", ephemeral=True)
                return
            conversation = repo.open(thread.id, interaction.guild_id, interaction.user.id)
            message = await thread.send(self._waiting("discuter"), allowed_mentions=discord.AllowedMentions.none())
            if deferred:
                follow = ("écrivez directement dans le fil pour continuer" if self.bot.conversation is not None
                          else "relancez /ia dans le fil pour continuer")
                await interaction.followup.send(f"🧭 Compris comme : **discussion**. Suite dans le fil {thread.mention} "
                                                f"({follow}).", ephemeral=True)
        else:
            await send_error(interaction, "Les discussions avec l'IA se font dans un salon textuel du serveur (Samae y ouvre un fil).",
                             title="Salon non pris en charge", tone="warning")
            return
        if self.bot.conversation is not None:  # 1.24.0 : même chemin que les messages du fil (contexte du projet)
            await self._converse(interaction, conversation, message, question)
            return
        history = repo.history(conversation.id)
        last_edit = 0.0

        async def progress(text: str) -> None:
            nonlocal last_edit
            if time.monotonic() - last_edit >= STREAM_EDIT_SECONDS:
                last_edit = time.monotonic()
                try:
                    await message.edit(content=text[:1900] + " ▌", allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    pass

        try:
            answer = await assistant.discuss(interaction.user.id, question, history, stream=progress)
        except AIError as exc:
            await message.edit(content=f"⚠️ L'IA n'a pas pu répondre : {exc}", allowed_mentions=discord.AllowedMentions.none())
            return
        repo.add(conversation.id, "user", question)
        repo.add(conversation.id, "assistant", answer.text)
        await message.edit(content=None, embed=ai_answer_embed(answer, title="Samae", subject=question),
                           allowed_mentions=discord.AllowedMentions.none())

    async def _converse(self, interaction: discord.Interaction, conversation, message: discord.Message, question: str) -> None:
        """Premier message d'une discussion /ia quand la conversation continue est active : Context Manager compris."""
        user = interaction.user
        admin = isinstance(user, discord.Member) and is_bot_admin(user, self.bot.settings.admin_role_name)
        actor = Actor(user.id, (getattr(user, "display_name", None) or user.name)[:100], admin, interaction.guild_id)
        try:
            turn = await self.bot.conversation.handle(conversation, actor, interaction.id, question)
        except AIError as exc:
            await message.edit(content=f"⚠️ L'IA n'a pas pu répondre : {exc}", allowed_mentions=discord.AllowedMentions.none())
            return
        model = getattr(self.bot.assistant.provider_for("discuter"), "model", "")
        answer = AssistantAnswer(turn.answer, model, turn.sources, (*turn.notes, *turn.warnings))
        await message.edit(content=None, embed=ai_answer_embed(answer, title="Samae", subject=question),
                           allowed_mentions=discord.AllowedMentions.none())
        if turn.follow_up:
            await message.channel.send(f"❓ {turn.follow_up}", allowed_mentions=discord.AllowedMentions.none())
        if turn.proposal is not None:
            panel = await message.channel.send(embed=proposal_embed(self.bot.conversation.describe(turn.proposal)),
                                               view=proposal_view(turn.proposal.id, turn.proposal.status),
                                               allowed_mentions=discord.AllowedMentions.none())
            self.bot.conversation.memory.set_panel(turn.proposal.id, panel.id)

    async def meeting(self, interaction: discord.Interaction, question: str, *, note: str | None = None) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        if assistant.provider_for("reunion") is None:
            await send_error(interaction, "Les questions sur les réunions demandent l'IA locale (AI_LOCAL_MODEL) : "
                             "les données de réunion ne sont jamais envoyées à une API externe.",
                             title="IA locale non configurée", tone="warning")
            return
        await self._defer(interaction)
        sources = meeting_sources(self.bot.meetings, self.bot.ai_minutes_repo, interaction.guild_id, question)
        try:
            answer = await assistant.meeting_question(interaction.user.id, question, sources)
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        await interaction.followup.send(note, embed=ai_answer_embed(answer, title="Réunions passées", subject=question),
                                        ephemeral=True)


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(AICog(bot))

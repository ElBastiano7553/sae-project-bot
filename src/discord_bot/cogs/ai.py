"""Commande /ia (lot 3) : option action Question, Bilan, Relecture, Discuter ou Réunion (une seule commande depuis 1.17.0).

Ouvertes à tous les membres. Désactivées proprement si AI_PROVIDER=none ; /ia action:relecture demande en plus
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
from src.config import load_link_catalog, load_planning
from src.discord_bot.bot import SaeBot, require_team_space, send_error
from src.discord_bot.embeds import ai_answer_embed
from src.discord_bot.single_command import Action, action_choices, run
from src.gitlab.api import GitLabAPIError
from src.services.ai_assistant import AIAssistant, QuotaExceeded
from src.services.content import load_message_templates
from src.services.history import PERIOD_LABELS, compute_stats, period_start
from src.services.knowledge import load_passages, search
from src.services.meeting_minutes import meeting_sources

log = logging.getLogger(__name__)

SUMMARY_PERIODS = [app_commands.Choice(name=PERIOD_LABELS[key], value=key) for key in ("24h", "7j", "30j")]
ACTIONS = {
    "question": Action("ask", "Poser une question sur le projet (réponse de l'IA à partir des documents de l'équipe)",
                       ("question",), ("question",)),
    "bilan": Action("summary", "Bilan de l'activité GitLab rédigé par l'IA (événements reçus par le bot)", ("periode",)),
    "relecture": Action("review", "Relecture d'une merge request GitLab par l'IA (aide, pas une validation)", ("mr",), ("mr",)),
    "discuter": Action("discuss", "Discuter avec l'IA dans un fil (historique court, effacé après 7 jours d'inactivité)",
                       ("question",), ("question",)),
    "reunion": Action("meeting", "Question sur les réunions passées (comptes rendus officiels et validés, IA locale)",
                      ("question",), ("question",)),
}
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

    @app_commands.command(
        name="ia", description="Assistant IA : question, bilan GitLab, relecture de MR, discussion, réunions passées",
        extras={"actions": ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="question, bilan (GitLab), relecture (MR), discuter (fil) ou reunion (réunions passées)",
        question="[question, discuter, reunion] Votre question ou message (500 caractères au plus)",
        periode="[bilan] Période (7 jours par défaut)",
        mr="[relecture] Numéro de la merge request (le n de !n)",
    )
    @app_commands.choices(action=action_choices(ACTIONS), periode=SUMMARY_PERIODS)
    async def ia(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        question: app_commands.Range[str, 3, 500] | None = None,
        periode: app_commands.Choice[str] | None = None,
        mr: app_commands.Range[int, 1, 1_000_000] | None = None,
    ) -> None:
        await run(self, interaction, action.value, {"question": question, "periode": periode, "mr": mr}, ACTIONS)

    async def ask(self, interaction: discord.Interaction, question: str) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        passages = search(
            load_passages(planning=load_planning(), catalog=load_link_catalog(), templates=load_message_templates()), question
        )
        try:
            answer = await assistant.ask(interaction.user.id, question, passages)
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        await interaction.followup.send(embed=ai_answer_embed(answer, title="Réponse", subject=question), ephemeral=True)

    async def summary(self, interaction: discord.Interaction, periode: app_commands.Choice[str] | None = None) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        period = periode.value if periode else "7j"
        await interaction.response.defer(ephemeral=True, thinking=True)
        since = period_start(period, dt.datetime.now(dt.UTC))
        records = self.bot.gitlab_events_repo.in_period(since)
        try:
            answer = await assistant.summarize(interaction.user.id, records, compute_stats(records, since), PERIOD_LABELS[period])
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        embed = ai_answer_embed(answer, title=f"Bilan GitLab : {PERIOD_LABELS[period]}")
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def review(self, interaction: discord.Interaction, mr: int) -> None:
        if self.bot.gitlab_api is None:
            await send_error(
                interaction,
                "/ia action:relecture lit la merge request sur GitLab : il faut GITLAB_ACCESS_TOKEN (scope read_api) et "
                "GITLAB_PROJECT_ID dans la configuration du bot (voir docs/ai.md).",
                title="API GitLab non configurée",
                tone="warning",
            )
            return
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            info = await self.bot.gitlab_api.merge_request(mr)
            diffs = await self.bot.gitlab_api.merge_request_diffs(mr)
            answer = await assistant.review(interaction.user.id, info, diffs)
        except (GitLabAPIError, AIError) as exc:
            await self._reply_error(interaction, exc)
            return
        embed = ai_answer_embed(answer, title=f"Relecture de !{info.iid} · {info.title}", url=info.web_url)
        await interaction.followup.send(embed=embed, ephemeral=True)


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
            await interaction.response.send_message(
                f"💬 Discussion avec Samae ouverte par {discord.utils.escape_markdown(interaction.user.display_name)}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            opener = await interaction.original_response()
            try:
                thread = await opener.create_thread(name=f"IA · {question}"[:THREAD_NAME_MAX], auto_archive_duration=1440)
            except discord.HTTPException:
                await interaction.followup.send("Impossible d'ouvrir un fil ici (droits du salon ?).", ephemeral=True)
                return
            conversation = repo.open(thread.id, interaction.guild_id, interaction.user.id)
            message = await thread.send(self._waiting("discuter"), allowed_mentions=discord.AllowedMentions.none())
        else:
            await send_error(interaction, "Utilisez /ia action:discuter dans un salon textuel du serveur (Samae y ouvre un fil).",
                             title="Salon non pris en charge", tone="warning")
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

    async def meeting(self, interaction: discord.Interaction, question: str) -> None:
        assistant = await self._assistant(interaction)
        if assistant is None:
            return
        if assistant.provider_for("reunion") is None:
            await send_error(interaction, "Les questions sur les réunions demandent l'IA locale (AI_LOCAL_MODEL) : "
                             "les données de réunion ne sont jamais envoyées à une API externe.",
                             title="IA locale non configurée", tone="warning")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        sources = meeting_sources(self.bot.meetings, self.bot.ai_minutes_repo, interaction.guild_id, question)
        try:
            answer = await assistant.meeting_question(interaction.user.id, question, sources)
        except AIError as exc:
            await self._reply_error(interaction, exc)
            return
        await interaction.followup.send(embed=ai_answer_embed(answer, title="Réunions passées", subject=question), ephemeral=True)


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(AICog(bot))

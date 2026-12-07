"""Commande /activite : résumé du projet, historique GitLab, statistiques ou contributions (option vue).

Ouvertes à tous les membres, réponses éphémères. Tout est calculé à partir des
événements enregistrés par le bot (voir services.history) : rien n'est estimé.
"""

from __future__ import annotations

import datetime as dt

import discord
from discord import app_commands
from discord.ext import commands

from src.discord_bot.bot import SaeBot, require_team_space, send_error
from src.config import load_link_catalog
from src.discord_bot.embeds import errors_embed, events_embed, leaderboard_embed, project_embed, stats_embed
from src.discord_bot.permissions import is_bot_admin
from src.gitlab.dispatcher import DEFAULT_BRANCH_KEY
from src.services.history import (
    PERIOD_LABELS,
    compute_leaderboard,
    compute_stats,
    period_start,
    previous_period,
    weekly_activity,
)

EVENT_LIMIT = 15
RECENT_EVENTS = 5
SEARCH_MAX = 100
ERRORS_TYPE = "errors"
EVENT_TYPES = {
    "push": "Pushs",
    "merge_request": "Merge requests",
    "pipeline": "Pipelines",
    "deployment": "Déploiements",
    ERRORS_TYPE: "Erreurs du bot (admins)",
}
PERIOD_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in PERIOD_LABELS.items()]
TYPE_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in EVENT_TYPES.items()]


VIEWS = {
    "resume": "Résumé",
    "evenements": "Événements",
    "stats": "Stats",
    "contributions": "Contributions",
}
VIEW_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in VIEWS.items()]
# Options propres à une seule vue : nom de l'option → vue où elle s'applique.
VIEW_OPTIONS = {"type": "evenements", "recherche": "evenements", "details": "contributions"}
DEFAULT_PERIODS = {"evenements": "7j", "stats": "7j", "contributions": "30j"}


def ignored_options_note(view: str, given: dict[str, bool]) -> str | None:
    """Courte note quand des options données ne s'appliquent pas à la vue choisie (elles sont ignorées)."""
    notes = [
        f"l'option `{name}` ne s'applique qu'à la vue {VIEWS[target]}"
        for name, target in VIEW_OPTIONS.items()
        if given.get(name) and target != view
    ]
    if view == "resume" and given.get("periode"):
        notes.append("l'option `periode` ne s'applique pas à la vue Résumé")
    if not notes:
        return None
    return "ℹ️ Option ignorée : " + " ; ".join(notes) + "."


class ActivityCog(commands.Cog):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Espace d'équipe : utilisable seulement sur le serveur principal (voir /setup serveur-principal)."""
        return require_team_space(interaction)

    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        member = interaction.user
        return isinstance(member, discord.Member) and is_bot_admin(member, self.bot.settings.admin_role_name)

    @app_commands.command(
        name="activite", description="Activité des dépôts : résumé, événements reçus, statistiques ou contributions"
    )
    @app_commands.guild_only()
    @app_commands.describe(
        vue="Ce qu'il faut afficher (Résumé par défaut)",
        periode="Période (7 jours par défaut, 30 jours pour Contributions ; sans effet sur Résumé)",
        type="Vue Événements : type d'événement",
        recherche="Vue Événements : texte cherché dans le titre, la branche ou l'auteur",
        details="Vue Contributions : afficher aussi les MR ouvertes et les commits",
    )
    @app_commands.choices(vue=VIEW_CHOICES, periode=PERIOD_CHOICES, type=TYPE_CHOICES)
    async def activite(
        self,
        interaction: discord.Interaction,
        vue: app_commands.Choice[str] | None = None,
        periode: app_commands.Choice[str] | None = None,
        type: app_commands.Choice[str] | None = None,
        recherche: app_commands.Range[str, 1, SEARCH_MAX] | None = None,
        details: bool = False,
    ) -> None:
        view = vue.value if vue else "resume"
        note = ignored_options_note(
            view, {"periode": periode is not None, "type": type is not None, "recherche": bool(recherche), "details": details}
        )
        period = periode.value if periode else DEFAULT_PERIODS.get(view, "7j")
        if view == "evenements":
            embed = self._events(interaction, period, type.value if type else None, recherche)
            if embed is None:
                await send_error(interaction, "Les erreurs du bot sont réservées aux administrateurs du bot.", title="Accès refusé")
                return
        elif view == "stats":
            embed = self._stats(period)
        elif view == "contributions":
            embed = self._contributions(period, details)
        else:
            embed = self._summary()
        await interaction.response.send_message(
            content=note, embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    def _summary(self) -> discord.Embed:
        repo = self.bot.gitlab_events_repo
        default_branch = self.bot.state_repo.get(DEFAULT_BRANCH_KEY)
        return project_embed(
            catalog=load_link_catalog(),
            default_branch=default_branch,
            latest_pipeline=repo.latest_pipeline(default_branch) if default_branch else None,
            merge_requests=repo.recent(("merge_request",), RECENT_EVENTS),
            pipelines=repo.recent(("pipeline",), RECENT_EVENTS),
            pushes=repo.recent(("push",), RECENT_EVENTS),
            gitlab_enabled=self.bot.settings.gitlab_webhooks_enabled,
        )

    def _events(self, interaction: discord.Interaction, period: str, kind: str | None, recherche: str | None) -> discord.Embed | None:
        """Embed de la vue Événements ; None si un non-admin demande les erreurs du bot."""
        since = period_start(period, dt.datetime.now(dt.UTC))
        if kind == ERRORS_TYPE:
            if not self._is_admin(interaction):
                return None
            errors = self.bot.bot_errors_repo.recent(since, EVENT_LIMIT)
            if recherche:
                needle = recherche.casefold()
                errors = [e for e in errors if needle in e.message.casefold() or needle in e.source.casefold()]
            return errors_embed(errors, period=PERIOD_LABELS[period])
        repo = self.bot.gitlab_events_repo
        records = repo.recent((kind,) if kind else (), EVENT_LIMIT, since=since, search=recherche)
        filters = " · ".join(
            part for part in (EVENT_TYPES[kind] if kind else "tous types", PERIOD_LABELS[period], f"« {recherche} »" if recherche else "") if part
        )
        return events_embed(records, filters=filters, coverage=repo.coverage(), limit=EVENT_LIMIT)

    def _stats(self, period: str) -> discord.Embed:
        now = dt.datetime.now(dt.UTC)
        repo = self.bot.gitlab_events_repo
        coverage = repo.coverage()
        since = period_start(period, now)
        previous = previous_period(period, now)
        # La comparaison n'a de sens que si l'historique couvre toute la période précédente.
        compare = previous is not None and coverage[0] is not None and coverage[0] <= previous[0]
        records = repo.in_period(previous[0] if compare else since)
        return stats_embed(
            compute_stats(records, since),
            period=PERIOD_LABELS[period],
            previous=compute_stats(records, *previous) if compare else None,
            weekly=weekly_activity(repo.in_period(period_start("30j", now)), now) if period in {"30j", "90j", "tout"} else [],
            coverage=coverage,
            gitlab_enabled=self.bot.settings.gitlab_webhooks_enabled,
        )

    def _contributions(self, period: str, details: bool) -> discord.Embed:
        repo = self.bot.gitlab_events_repo
        records = repo.in_period(period_start(period, dt.datetime.now(dt.UTC)), ("push", "merge_request"))
        board = compute_leaderboard(records, repo.user_names())
        return leaderboard_embed(board, period=PERIOD_LABELS[period], details=details)


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(ActivityCog(bot))

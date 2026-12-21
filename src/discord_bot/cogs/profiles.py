"""/profil (1.23.0, docs/profils.md) : profil de chaque membre, repéré par son identifiant Discord.

Adaptateur seulement : identifier la personne, appeler ``ProfileService`` (qui décide des droits et de ce que
chacun peut voir), répondre en éphémère. Aucune mention ne notifie.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from src.discord_bot.bot import SaeBot, require_team_space, send_error
from src.discord_bot.embeds import add_field, make_embed, success_embed
from src.discord_bot.permissions import is_bot_admin
from src.discord_bot.single_command import Action, action_choices, run
from src.services import text_limits as limits
from src.services.design import escape_markdown as _md
from src.services.meetings import Actor, MeetingError
from src.services.profiles import DECLARED_FIELDS, FIELDS, OFFICIAL_FIELDS, ProfileView

PROFIL_ACTIONS = {
    "voir": Action("show", "Voir un profil (le vôtre par défaut) : chacun ne voit que ce qui lui est permis", ("membre",)),
    "equipe": Action("team", "Rôles et responsabilités de l'équipe (champs privés masqués)"),
    "modifier": Action("edit", "Renseigner vos compétences, intérêts, disponibilités ou leur visibilité",
                       ("champ", "valeur"), ("champ",)),
    "definir": Action("define", "Admins : rôle, statut du rôle, responsabilités ou missions d'un membre",
                      ("membre", "champ", "valeur"), ("membre", "champ"), admin=True),
    "historique": Action("history", "Modifications d'un profil (le vôtre, ou celui d'un membre pour les admins)", ("membre",)),
}
FIELD_CHOICES = [
    app_commands.Choice(name=f"{spec.label} ({'admins' if spec.official else 'vous'})"[:100], value=key)
    for key, spec in FIELDS.items()
]


def _view_embed(view: ProfileView, *, own: bool) -> discord.Embed:
    embed = make_embed(f"Profil de {_md(view.name)}", None, footer=f"Mis à jour le {view.updated_at[:10]} · Samae")
    for label, value in view.lines:
        add_field(embed, label, limits.truncate(_md(value), limits.FIELD_VALUE))
    if view.hidden:
        add_field(embed, "Champs privés", f"{view.hidden} champ(s) renseigné(s), visibles seulement par le membre.")
    if own:
        add_field(embed, "Modifier", "Vos champs : `/profil action:modifier champ:… valeur:…`. "
                  "Rôle, responsabilités et missions : un administrateur les renseigne.")
    return embed


class ProfilesCog(commands.Cog):
    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot

    @app_commands.command(name="profil", description="Profils des membres : rôle, compétences déclarées, missions",
                          extras={"actions": PROFIL_ACTIONS})
    @app_commands.guild_only()
    @app_commands.describe(
        action="voir, equipe, modifier (vos champs), definir (admins), historique",
        membre="[voir, historique] Membre (vous par défaut) · [definir] membre concerné",
        champ="[modifier] un de vos champs · [definir] un champ officiel",
        valeur="[modifier, definir] Nouvelle valeur (vide pour effacer) · visibilité : prive ou equipe",
    )
    @app_commands.choices(action=action_choices(PROFIL_ACTIONS), champ=FIELD_CHOICES)
    async def profil(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        membre: discord.Member | None = None,
        champ: app_commands.Choice[str] | None = None,
        valeur: app_commands.Range[str, 0, 300] | None = None,
    ) -> None:
        values = {"membre": membre, "champ": champ.value if champ else None, "valeur": valeur}
        await run(self, interaction, action.value, values, PROFIL_ACTIONS)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return require_team_space(interaction)

    def _actor(self, interaction: discord.Interaction) -> Actor:
        user = interaction.user
        admin = isinstance(user, discord.Member) and is_bot_admin(user, self.bot.settings.admin_role_name)
        return Actor(user.id, (getattr(user, "display_name", None) or str(user))[:100], admin, interaction.guild_id)

    async def show(self, interaction: discord.Interaction, membre: discord.Member | None = None) -> None:
        actor = self._actor(interaction)
        target = membre.id if membre else actor.user_id
        view = self.bot.profiles.view(actor, target)
        if view is None:
            who = "Vous n'avez" if target == actor.user_id else "Ce membre n'a"
            await send_error(interaction, f"{who} pas encore de profil : un administrateur le crée avec /profil action:definir.",
                             title="Pas de profil", tone="warning")
            return
        await interaction.response.send_message(embed=_view_embed(view, own=target == actor.user_id), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    async def team(self, interaction: discord.Interaction) -> None:
        views = self.bot.profiles.team(self._actor(interaction))
        lines = [f"**{_md(v.name)}** · " + " · ".join(_md(value) for label, value in v.lines
                                                     if label in ("Rôle dans le projet", "Responsabilités"))
                 for v in views] or ["Aucun profil pour le moment."]
        embed = make_embed("Équipe", limits.truncate("\n".join(lines), limits.EMBED_DESCRIPTION),
                           footer="Rôles « à confirmer » tant qu'un administrateur ne les a pas confirmés · Samae")
        await interaction.response.send_message(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def edit(self, interaction: discord.Interaction, champ: str, valeur: str = "") -> None:
        if champ in OFFICIAL_FIELDS:
            await send_error(interaction, f"« {FIELDS[champ].label} » est renseigné par un administrateur "
                             "(/profil action:definir).", title="Champ officiel", tone="warning")
            return
        await self._write(interaction, lambda actor: self.bot.profiles.update_own(actor, champ, valeur), champ)

    async def define(self, interaction: discord.Interaction, membre: discord.Member, champ: str, valeur: str = "") -> None:
        if champ in DECLARED_FIELDS:
            await send_error(interaction, f"« {FIELDS[champ].label} » est déclaré par le membre lui-même : personne ne "
                             "l'écrit à sa place.", title="Champ déclaré", tone="warning")
            return

        def write(actor: Actor) -> bool:
            changed = self.bot.profiles.admin_set(actor, membre.id, champ, valeur)
            if self.bot.profiles.repo.get(membre.id).display_name == "":  # nom affiché par défaut à la création
                self.bot.profiles.admin_set(actor, membre.id, "nom", membre.display_name[:100])
            return changed

        await self._write(interaction, write, champ, target=membre.display_name)
        self.bot.record_admin_action(interaction, "profil definir", str(membre.id), champ)

    async def _write(self, interaction: discord.Interaction, write, champ: str, *, target: str | None = None) -> None:
        try:
            changed = write(self._actor(interaction))
        except MeetingError as exc:
            await send_error(interaction, str(exc), title=exc.title, tone="warning")
            return
        who = f" de {_md(target)}" if target else ""
        message = (f"« {FIELDS[champ].label} »{who} est à jour (ancienne valeur gardée dans l'historique)." if changed
                   else f"« {FIELDS[champ].label} »{who} avait déjà cette valeur : rien n'a changé.")
        await interaction.response.send_message(embed=success_embed(message), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    async def history(self, interaction: discord.Interaction, membre: discord.Member | None = None) -> None:
        actor = self._actor(interaction)
        target = membre.id if membre else actor.user_id
        try:
            changes = self.bot.profiles.history(actor, target)
        except MeetingError as exc:
            await send_error(interaction, str(exc), title=exc.title, tone="warning")
            return
        labels = {spec.column: spec.label for spec in FIELDS.values()}
        lines = [f"`{c.changed_at[:16]}` · {labels.get(c.field, c.field)} : {_md(c.old_value or '∅')} → "
                 f"{_md(c.new_value or '∅')} (par {_md(c.changed_by_name or str(c.changed_by))})" for c in changes]
        embed = make_embed("Historique du profil", limits.truncate("\n".join(lines) or "Aucune modification.",
                                                                    limits.EMBED_DESCRIPTION))
        await interaction.response.send_message(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(ProfilesCog(bot))

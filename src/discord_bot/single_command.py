"""Commandes uniques : une option ``action`` remplace les sous-commandes (depuis 1.17.0).

Chaque commande (/admin, /refonte, /ia, /projet, /idee, /tierlist, /debat, /reunion, /suivi) décrit
ses actions dans un tableau ``{action: Action}`` rangé dans ``extras["actions"]`` de la commande.
Ce tableau sert à trois choses :

* **avant l'action** (``prepare``) : refus des actions d'administration pour les autres membres,
  vérification des options obligatoires pour l'action choisie (Discord ne peut plus les imposer),
  et note pour les options données mais sans effet sur cette action ;
* **l'appel** (``run``) : la méthode de l'action reçoit seulement ses options, sous leur nom ;
* **l'aide** (``discord_bot.help_ui``) : chaque action y apparaît comme avant, avec ses options et
  son accès, sous la forme ``/commande action:nom``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import discord
from discord import app_commands

from src.discord_bot.bot import send_error
from src.discord_bot.permissions import is_bot_admin

ADMIN_REFUSAL = (
    "Cette action est réservée aux administrateurs du bot (permission « Gérer le serveur » "
    "ou rôle défini dans ADMIN_ROLE_NAME)."
)


@dataclass(frozen=True)
class Action:
    handler: str  # méthode du cog appelée avec (interaction, **options utiles)
    description: str  # affichée dans l'aide (ancienne description de la sous-commande)
    options: tuple[str, ...] = ()  # options utilisées par cette action (dans l'ordre de la méthode)
    required: tuple[str, ...] = ()  # options obligatoires pour cette action
    admin: bool = False  # réservée aux administrateurs du bot (refusée à l'exécution)
    # Longueurs propres à cette action quand l'option est partagée avec d'autres : (option, min, max).
    lengths: tuple[tuple[str, int, int], ...] = ()


Actions = Mapping[str, Action]


def action_choices(actions: Actions) -> list[app_commands.Choice[str]]:
    """Choix de l'option ``action`` : le nom affiché est le nom de l'ancienne sous-commande."""
    return [app_commands.Choice(name=key, value=key) for key in actions]


def _given(value: object) -> bool:
    return value is not None and value != ""


def ignored_options_note(action: str, values: Mapping[str, object], actions: Actions) -> str | None:
    """Note courte pour les options données mais sans effet sur l'action choisie (None s'il n'y en a pas)."""
    notes = []
    for name, value in values.items():
        if not _given(value) or name in actions[action].options:
            continue
        users = [key for key, spec in actions.items() if name in spec.options]
        target = f"l'action {users[0]}" if len(users) == 1 else "les actions " + ", ".join(users)
        notes.append(f"l'option `{name}` ne sert qu'à {target}")
    if not notes:
        return None
    return "ℹ️ Option ignorée : " + " ; ".join(notes) + "."


def missing_options(action: str, values: Mapping[str, object], actions: Actions) -> list[str]:
    return [name for name in actions[action].required if not _given(values.get(name))]


async def prepare(
    interaction: discord.Interaction, action: str, values: Mapping[str, object], actions: Actions
) -> tuple[bool, str | None]:
    """(vrai si l'action peut s'exécuter, note d'options ignorées). Répond déjà à l'utilisateur en cas de refus."""
    spec = actions[action]
    if spec.admin and not _is_admin(interaction):
        await send_error(interaction, ADMIN_REFUSAL, title="Accès refusé")
        return False, None
    missing = missing_options(action, values, actions)
    if missing:
        names = ", ".join(f"`{name}`" for name in missing)
        option, pronoun = ("les options", "les") if len(missing) > 1 else ("l'option", "la")
        await send_error(
            interaction,
            f"L'action {action} demande {option} {names}. Relancez la commande en {pronoun} remplissant.",
            title="Option manquante",
            tone="warning",
        )
        return False, None
    for name, low, high in spec.lengths:
        value = values.get(name)
        if isinstance(value, str) and not low <= len(value) <= high:
            await send_error(
                interaction,
                f"Pour l'action {action}, l'option `{name}` doit faire de {low} à {high} caractères ({len(value)} actuellement).",
                title="Option trop longue" if len(value) > high else "Option trop courte",
                tone="warning",
            )
            return False, None
    return True, ignored_options_note(action, values, actions)


async def run(cog: object, interaction: discord.Interaction, action: str, values: Mapping[str, object], actions: Actions) -> None:
    """Vérifie, appelle la méthode de l'action avec ses seules options données, puis envoie la note éventuelle.

    Une option absente n'est pas transmise : la valeur par défaut de la méthode s'applique (comme avant)."""
    ok, note = await prepare(interaction, action, values, actions)
    if not ok:
        return
    spec = actions[action]
    kwargs = {name: values[name] for name in spec.options if _given(values.get(name))}
    await getattr(cog, spec.handler)(interaction, **kwargs)
    await send_note(interaction, note)


def _is_admin(interaction: discord.Interaction) -> bool:
    member = interaction.user
    settings = getattr(interaction.client, "settings", None)
    return isinstance(member, discord.Member) and is_bot_admin(member, getattr(settings, "admin_role_name", None))


async def send_note(interaction: discord.Interaction, note: str | None) -> None:
    """Envoie la note d'options ignorées après la réponse de l'action (rien après un formulaire)."""
    if not note:
        return
    response = interaction.response
    if not response.is_done():
        await response.send_message(note, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        return
    if getattr(response, "type", None) == discord.InteractionResponseType.modal:
        return  # un formulaire est ouvert : la note n'apporterait rien
    try:
        await interaction.followup.send(note, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass  # la note est un confort : son échec ne doit pas masquer la réponse de l'action

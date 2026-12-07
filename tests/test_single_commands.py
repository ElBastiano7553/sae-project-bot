"""Commandes uniques (1.17.0) : une option ``action`` remplace les sous-commandes.

Vérifie les limites de Discord pour toutes les commandes, la cohérence des tableaux d'actions
(``extras["actions"]``) avec les options et les méthodes des cogs, et le comportement commun :
options obligatoires vérifiées par le bot, options sans effet signalées, actions d'administration
refusées aux autres membres.
"""

from __future__ import annotations

import inspect

import pytest
from discord import app_commands

from src.config import Settings
from src.discord_bot.bot import EXTENSIONS, SaeBot
from src.discord_bot.single_command import ignored_options_note, missing_options
from tests.test_command_handlers import GUILD_ID, FakeInteraction, embed_text

SINGLE_COMMANDS = {"admin", "refonte", "ia", "idee", "tierlist", "debat", "projet", "reunion", "suivi"}


@pytest.fixture
async def bot(db):
    instance = SaeBot(Settings.from_env({"DISCORD_GUILD_ID": str(GUILD_ID)}, require_token=False), db)
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    yield instance
    await instance.close()


def top_commands(bot):
    return {c.name: c for c in bot.tree.get_commands()}


def leaves(bot):
    def visit(command):
        if isinstance(command, app_commands.Group):
            for sub in command.commands:
                yield from visit(sub)
        else:
            yield command

    for command in bot.tree.get_commands():
        yield from visit(command)


def choice(value):
    return app_commands.Choice(name=value, value=value)


async def test_every_command_fits_discord_option_limits(bot):
    """≤ 25 options par commande, ≤ 25 choix par option, descriptions d'options de 1 à 100 caractères."""
    for command in leaves(bot):
        assert len(command.parameters) <= 25, command.qualified_name
        for param in command.parameters:
            assert len(param.choices) <= 25, f"{command.qualified_name} {param.name}"
            assert 1 <= len(param.description) <= 100, f"{command.qualified_name} {param.name} : {param.description!r}"


async def test_single_commands_are_plain_commands_with_an_action_option(bot):
    commands = top_commands(bot)
    for name in SINGLE_COMMANDS:
        command = commands[name]
        assert not isinstance(command, app_commands.Group), name
        action = command.parameters[0]
        assert action.name == "action" and action.required
        assert [c.value for c in action.choices] == list(command.extras["actions"]), name


async def test_action_tables_match_options_and_cog_methods(bot):
    for command in leaves(bot):
        actions = command.extras.get("actions")
        if not actions:
            continue
        params = {p.name for p in command.parameters} - {"action"}
        used = set()
        cog = command.binding
        for key, spec in actions.items():
            assert set(spec.required) <= set(spec.options), f"{command.name} {key}"
            assert set(spec.options) <= params, f"{command.name} {key} : options inconnues"
            used |= set(spec.options)
            method = getattr(cog, spec.handler)
            signature = inspect.signature(method)
            for option in spec.options:
                assert option in signature.parameters, f"{command.name} {key} : {spec.handler} ne reçoit pas {option}"
            for name, param in list(signature.parameters.items())[1:]:
                assert param.default is not inspect.Parameter.empty or name in spec.required, (
                    f"{command.name} {key} : {name} obligatoire pour {spec.handler} mais pas dans required"
                )
        assert used == params, f"{command.name} : options sans action {params - used}"


async def test_option_descriptions_name_their_actions(bot):
    """Chaque option propre à certaines actions l'annonce dans sa description : « [ouvrir] Sujet du débat »."""
    for command in leaves(bot):
        actions = command.extras.get("actions")
        if not actions:
            continue
        for param in command.parameters[1:]:
            users = [key for key, spec in actions.items() if param.name in spec.options]
            if len(users) < len(actions):
                assert param.description.startswith("["), f"{command.name} {param.name}"


def test_note_and_missing_options_helpers():
    from src.discord_bot.single_command import Action

    actions = {"a": Action("f", "A", ("x",), ("x",)), "b": Action("g", "B", ("y",)), "c": Action("h", "C", ("y",))}
    assert missing_options("a", {"x": None, "y": 3}, actions) == ["x"]
    assert ignored_options_note("a", {"x": 1, "y": None}, actions) is None
    note = ignored_options_note("a", {"x": 1, "y": 2}, actions)
    assert note == "ℹ️ Option ignorée : l'option `y` ne sert qu'à les actions b, c."


@pytest.fixture
def as_admin(monkeypatch):
    from src.discord_bot import single_command

    monkeypatch.setattr(single_command, "_is_admin", lambda interaction: True)


async def test_missing_required_option_is_explained(bot, as_admin):
    ia = bot.get_cog("AICog")
    interaction = FakeInteraction(bot)
    await ia.ia.callback(ia, interaction, action=choice("question"))
    sent = interaction.response.sent[0]
    assert sent["ephemeral"] and "Option manquante" in embed_text(sent["embed"])
    assert "`question`" in embed_text(sent["embed"])

    admin = bot.get_cog("AdminCog")
    interaction = FakeInteraction(bot)
    await admin.admin.callback(admin, interaction, action=choice("reconstruire"))
    assert "`message`" in embed_text(interaction.response.sent[0]["embed"])


async def test_ignored_option_is_noted_after_the_answer(bot):
    ia = bot.get_cog("AICog")
    interaction = FakeInteraction(bot)
    await ia.ia.callback(ia, interaction, action=choice("bilan"), mr=12)
    assert "IA est désactivée" in embed_text(interaction.response.sent[0]["embed"])  # même réponse qu'avant
    assert interaction.followup.sent[0]["content"] == "ℹ️ Option ignorée : l'option `mr` ne sert qu'à l'action relecture."
    assert interaction.followup.sent[0]["ephemeral"]


async def test_action_runs_the_former_subcommand(bot, as_admin):
    admin = bot.get_cog("AdminCog")
    interaction = FakeInteraction(bot)
    await admin.admin.callback(admin, interaction, action=choice("actualiser"), message="liens")
    assert "pas encore été configuré" in interaction.response.sent[0]["content"]
    assert interaction.followup.sent == []  # option utile : pas de note


@pytest.mark.parametrize("name", sorted(SINGLE_COMMANDS))
async def test_admin_actions_are_refused_to_members(bot, name):
    """Un membre sans droits (FakeUser n'est pas un discord.Member) : chaque action d'administration est refusée."""
    command = top_commands(bot)[name]
    for key, spec in command.extras["actions"].items():
        if not spec.admin:
            continue
        interaction = FakeInteraction(bot)
        values = {p.name: None for p in command.parameters[1:]}
        from src.discord_bot.single_command import run

        await run(command.binding, interaction, key, values, command.extras["actions"])
        assert "réservée aux administrateurs" in embed_text(interaction.response.sent[0]["embed"]), f"{name} {key}"


async def test_shared_option_keeps_the_length_of_each_action(bot):
    """/reunion : texte vaut 100 caractères au plus pour ajouter-point, 500 pour ajouter-decision."""
    reunion = bot.get_cog("MeetingsCog")
    interaction = FakeInteraction(bot)
    await reunion.reunion.callback(reunion, interaction, action=choice("ajouter-point"), texte="x" * 150)
    text = embed_text(interaction.response.sent[0]["embed"])
    assert "Option trop longue" in text and "de 2 à 100 caractères" in text


async def test_tracker_add_refuses_the_changelog_sheet(bot):
    """/suivi : onglet garde ses 8 choix (CHANGELOG compris) mais l'action ajouter refuse CHANGELOG."""
    tracker = bot.get_cog("TrackerCog")
    interaction = FakeInteraction(bot)
    await tracker.suivi.callback(tracker, interaction, action=choice("ajouter"), onglet=choice("CHANGELOG"), texte="Nouvelle ligne")
    text = embed_text(interaction.response.sent[0]["embed"])
    assert "Onglet non modifiable" in text and "CHANGELOG" in text

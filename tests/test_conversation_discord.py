"""Conversation continue côté Discord (1.24.0) : seuls les fils ouverts par Samae, jamais les bots, jamais deux fois
le même message, intent « Message Content » sans activer le compte rendu hebdomadaire. Faux objets Discord."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord
import pytest

from src.config import Settings
from src.discord_bot.bot import EXTENSIONS, SaeBot
from src.discord_bot.conversation_ui import ProposalButton, ThreadButton, seed_from_embed
from tests.test_command_handlers import GUILD_ID, FakeInteraction

SAMAE_ID = 999


class FakeThread(discord.Thread):
    def __init__(self, thread_id: int, owner_id: int) -> None:  # pas d'appel au constructeur de discord.py
        self.id = thread_id
        self.owner_id = owner_id
        self.sent: list[dict] = []

    async def send(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})
        return FakeSent(len(self.sent))


class FakeSent:
    def __init__(self, message_id: int) -> None:
        self.id = message_id
        self.edits: list[dict] = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


def message(thread, *, message_id=1, author_id=2, bot=False, content="Parlons de l'arme", guild_id=GUILD_ID):
    replies: list[FakeSent] = []

    async def reply(content=None, **kwargs):
        sent = FakeSent(100 + len(replies))
        sent.content = content
        replies.append(sent)
        return sent

    author = SimpleNamespace(id=author_id, bot=bot, display_name="Membre", name="membre")
    msg = SimpleNamespace(id=message_id, author=author, webhook_id=None, channel=thread, guild=SimpleNamespace(id=guild_id),
                          type=discord.MessageType.default, content=content, reply=reply)
    msg.replies = replies
    return msg


async def make_bot(db, monkeypatch, **env):
    settings = Settings.from_env({"DISCORD_GUILD_ID": str(GUILD_ID), "AI_PROVIDER": "fake", "AI_COOLDOWN_SECONDS": "0",
                                  "AI_THREADS_ENABLED": "true", **env}, require_token=False)
    monkeypatch.setattr(SaeBot, "user", property(lambda self: SimpleNamespace(id=SAMAE_ID)))
    instance = SaeBot(settings, db)
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    return instance


@pytest.fixture
async def conv_bot(db, monkeypatch):
    instance = await make_bot(db, monkeypatch)
    yield instance
    await instance.close()


def test_message_content_intent_follows_threads_without_enabling_weekly_reports():
    base = {"DISCORD_GUILD_ID": "1"}
    threads = Settings.from_env({**base, "AI_PROVIDER": "fake", "AI_THREADS_ENABLED": "true"}, require_token=False)
    assert threads.message_content_needed and threads.conversation_threads_enabled
    assert not threads.weekly_reports_enabled and not threads.ai_minutes_enabled
    no_ai = Settings.from_env({**base, "AI_PROVIDER": "none", "AI_THREADS_ENABLED": "true"}, require_token=False)
    assert not no_ai.message_content_needed  # AI_PROVIDER=none : rien ne dépend de l'IA, pas d'intent demandé
    off = Settings.from_env({**base, "AI_PROVIDER": "fake"}, require_token=False)
    assert not off.message_content_needed and not off.conversation_threads_enabled


async def test_bot_requests_message_content_only_when_threads_are_on(db, monkeypatch):
    on = await make_bot(db, monkeypatch)
    try:
        assert on.intents.message_content and on.conversation is not None
    finally:
        await on.close()
    off = SaeBot(Settings.from_env({"DISCORD_GUILD_ID": str(GUILD_ID), "AI_PROVIDER": "fake"}, require_token=False), db)
    try:
        assert not off.intents.message_content and off.conversation is None
    finally:
        await off.close()


async def test_only_human_messages_in_samae_threads_are_answered_once(conv_bot):
    cog = conv_bot.get_cog("ConversationCog")
    thread = FakeThread(500, SAMAE_ID)
    conv_bot.ai_conversations.open(500, GUILD_ID, 2)

    from_bot = message(thread, message_id=1, bot=True)
    await cog.on_message(from_bot)
    assert from_bot.replies == []  # jamais un bot (ni Samae lui-même) : pas de boucle

    foreign = FakeThread(501, owner_id=123)  # fil ouvert par un membre
    conv_bot.ai_conversations.open(501, GUILD_ID, 2)
    other = message(foreign, message_id=2)
    await cog.on_message(other)
    assert other.replies == []

    unknown = message(FakeThread(502, SAMAE_ID), message_id=3)  # fil de Samae sans conversation (ex. réunion)
    await cog.on_message(unknown)
    assert unknown.replies == []

    elsewhere = message(thread, message_id=4, guild_id=77)
    await cog.on_message(elsewhere)
    assert elsewhere.replies == []

    msg = message(thread, message_id=5)
    await asyncio.gather(cog.on_message(msg), cog.on_message(msg))  # même message livré deux fois
    assert len(msg.replies) == 1
    final = msg.replies[0].edits[-1]
    assert final["embed"].title.endswith("Samae") and final["allowed_mentions"].users is False
    conv = conv_bot.ai_conversations.by_thread(500, active_days=None)
    assert ("user", "Membre : Parlons de l'arme") in conv_bot.ai_conversations.history(conv.id)


async def test_proposal_buttons_refuse_non_admins(conv_bot):
    interaction = FakeInteraction(conv_bot)
    interaction.guild = SimpleNamespace(id=GUILD_ID, get_member=lambda _id: None, fetch_member=None)

    async def no_member(_id):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "absent")

    interaction.guild.fetch_member = no_member
    await ProposalButton(1, "ok").callback(interaction)
    assert "Seul un administrateur" in interaction.response.sent[0]["content"]


async def test_thread_button_is_reserved_to_the_asker(conv_bot):
    interaction = FakeInteraction(conv_bot)
    await ThreadButton(interaction.user.id + 1).callback(interaction)
    assert "Seule la personne" in interaction.response.sent[0]["content"]


def test_seed_is_read_back_from_the_answer_embed():
    ia = discord.Embed(description="> Quelle arme ?\n\nUne lance [1].")
    assert seed_from_embed(SimpleNamespace(embeds=[ia])) == ("Quelle arme ?", "Une lance [1].")
    project = discord.Embed(description="Trois idées en attente.").set_footer(text="Demande : idées en attente ? · Samae")
    assert seed_from_embed(SimpleNamespace(embeds=[project])) == ("idées en attente ?", "Trois idées en attente.")

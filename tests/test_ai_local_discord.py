"""IA locale (1.20.0), côté Discord : /ia action:reunion et discuter, boutons du brouillon, publication, démarrage."""

from __future__ import annotations

import json

import discord
import pytest

from src.config import Settings
from src.discord_bot.ai_minutes_ui import MinutesButton, deliver_draft, publish, review_view, split_text
from src.discord_bot.bot import EXTENSIONS, SaeBot
from src.services.meetings import DECISION, Actor
from tests.test_command_handlers import GUILD_ID, FakeInteraction, cog, embed_text

LEADER = Actor(7, "Alice", False, GUILD_ID)  # FakeUser : id 7
ADMIN = Actor(1, "Admin", True, GUILD_ID)


async def make_bot(db, **env):
    settings = Settings.from_env({"DISCORD_GUILD_ID": str(GUILD_ID), "AI_COOLDOWN_SECONDS": "0", **env}, require_token=False)
    instance = SaeBot(settings, db)
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    return instance


@pytest.fixture
async def ai_bot(db):
    instance = await make_bot(db, AI_PROVIDER="fake")
    yield instance
    await instance.close()


def finished_meeting(bot, *, decision="Garder Godot comme moteur") -> int:
    meeting_id = bot.meetings.repo.create(title="Choix du moteur", description="", objectives="", leader=LEADER.ref,
                                          participants=[], steps=["Moteur"], planned_minutes=None, channel_id=None,
                                          created_by=ADMIN.ref, guild_id=GUILD_ID)
    bot.meetings.start(meeting_id, LEADER)
    bot.meetings.add_note(meeting_id, LEADER, DECISION, decision)
    bot.meetings.finish(meeting_id, LEADER)
    return meeting_id


async def test_bot_builds_router_and_keeps_minutes_worker_off_by_default(db):
    bot = await make_bot(db, AI_PROVIDER="local", AI_LOCAL_MODEL="samae-qwen")
    try:
        assert bot.ai_router.for_task("compte_rendu").name == "local" and bot.assistant is not None
        bot.start_ai_worker()
        assert bot.ai_worker is None  # AI_MINUTES_ENABLED=false par défaut
    finally:
        await bot.close()


async def test_minutes_worker_starts_only_when_enabled(db):
    bot = await make_bot(db, AI_PROVIDER="local", AI_LOCAL_MODEL="samae-qwen", AI_MINUTES_ENABLED="true")
    try:
        bot.start_ai_worker()
        assert bot.ai_worker is not None and bot.ai_worker.running
    finally:
        await bot.close()
    assert bot.ai_worker is None


async def test_meeting_question_uses_only_official_and_validated_reports(ai_bot):
    meeting_id = finished_meeting(ai_bot)
    ai_bot.ai_provider.replies = ["Le moteur retenu est Godot [1]."]
    interaction = FakeInteraction(ai_bot)
    await cog(ai_bot, "AICog").meeting(interaction, question="Quel moteur de jeu avons-nous choisi ?")
    embed = interaction.followup.sent[0]["embed"]
    assert "Godot [1]" in embed_text(embed) and f"Réunion #{meeting_id}" in embed_text(embed)
    system, prompt, _ = ai_bot.ai_provider.calls[0]
    assert "compte rendu officiel" in prompt and "Garder Godot" in prompt and "proposition comme une décision" in system


async def test_meeting_question_without_sources_does_not_call_the_ai(ai_bot):
    interaction = FakeInteraction(ai_bot)
    await cog(ai_bot, "AICog").meeting(interaction, question="Qu'a-t-on dit sur la musique ?")
    assert "Aucun compte rendu" in embed_text(interaction.followup.sent[0]["embed"])
    assert ai_bot.ai_provider.calls == []


async def test_meeting_question_refused_without_local_model(db):
    bot = await make_bot(db, AI_PROVIDER="anthropic", AI_API_KEY="k" * 40)
    try:
        interaction = FakeInteraction(bot)
        await cog(bot, "AICog").meeting(interaction, question="Qu'a-t-on décidé ?")
        assert "jamais envoyées à une API externe" in embed_text(interaction.response.sent[0]["embed"])
    finally:
        await bot.close()


async def test_discuss_outside_a_text_channel_is_explained(ai_bot):
    interaction = FakeInteraction(ai_bot)
    interaction.channel = None
    await cog(ai_bot, "AICog").discuss(interaction, question="Bonjour")
    assert "salon textuel" in embed_text(interaction.response.sent[0]["embed"])


async def test_discuss_continues_an_existing_thread_with_history(ai_bot, monkeypatch):
    class FakeThread:
        id = 9001

    class FakeMessage:
        def __init__(self):
            self.edits = []

        async def edit(self, **kwargs):
            self.edits.append(kwargs)

    monkeypatch.setattr(discord, "Thread", FakeThread)
    conv = ai_bot.ai_conversations.open(FakeThread.id, GUILD_ID, 7)
    ai_bot.ai_conversations.add(conv.id, "user", "On parlait des sprites")
    message = FakeMessage()
    interaction = FakeInteraction(ai_bot)
    interaction.channel = FakeThread()

    async def original_response():
        return message

    interaction.original_response = original_response
    ai_bot.ai_provider.replies = ["Oui, refaites les sprites."]
    await cog(ai_bot, "AICog").discuss(interaction, question="Et ensuite ?")
    assert "réfléchit" in interaction.response.sent[0]["content"]
    assert "Oui, refaites les sprites." in embed_text(message.edits[-1]["embed"])
    assert "On parlait des sprites" in ai_bot.ai_provider.calls[0][1]
    assert [r for r, _ in ai_bot.ai_conversations.history(conv.id)] == ["user", "user", "assistant"]


def test_split_text_respects_discord_limits():
    parts = split_text("\n".join(f"ligne {i} " + "x" * 300 for i in range(30)) + "\n" + "y" * 5000)
    assert all(len(p) <= 1900 for p in parts) and "".join(parts).count("y") == 5000


def test_review_buttons_are_persistent():
    view = review_view(12)
    assert view.timeout is None
    assert [i.custom_id for i in view.children] == ["samae:aimin:12:ok", "samae:aimin:12:edit", "samae:aimin:12:no"]


async def create_draft(bot) -> int:
    meeting_id = finished_meeting(bot)
    return bot.ai_minutes_repo.create(meeting_id=meeting_id, job_id=None, model="qwen-test",
                                      content_json=json.dumps({}), draft_markdown="**Brouillon** de test")


class Sent:
    def __init__(self):
        self.messages = []

    async def send(self, content=None, **kwargs):
        self.messages.append((content, kwargs))
        return type("M", (), {"id": len(self.messages)})()


async def test_draft_is_sent_once_to_the_leader_with_buttons(ai_bot, monkeypatch):
    minutes_id = await create_draft(ai_bot)
    leader = Sent()
    monkeypatch.setattr(ai_bot, "get_user", lambda uid: leader if uid == LEADER.user_id else None)
    assert await deliver_draft(ai_bot, minutes_id)
    assert not await deliver_draft(ai_bot, minutes_id)  # une seule fois
    contents = [c for c, _ in leader.messages]
    assert "Brouillon de compte rendu IA" in contents[0] and "Rien n'est publié" in contents[0]
    assert leader.messages[0][1]["file"].filename.endswith(".md")
    assert all(kw["allowed_mentions"].to_dict() == discord.AllowedMentions.none().to_dict() for _, kw in leader.messages)
    assert isinstance(leader.messages[-1][1]["view"], discord.ui.View)


async def test_buttons_validate_then_publish_or_open_modals(ai_bot, monkeypatch):
    minutes_id = await create_draft(ai_bot)
    channel = Sent()
    channel.id = 555
    detail = ai_bot.meetings.get(ai_bot.ai_minutes_repo.get(minutes_id).meeting_id)
    ai_bot.meetings.set_report_messages(detail.meeting.id, 555, [1])
    monkeypatch.setattr(ai_bot, "get_channel", lambda cid: channel if cid == 555 else None)
    # Un membre qui n'est ni responsable ni admin : refus.
    stranger = FakeInteraction(ai_bot)
    stranger.user = type("U", (), {"id": 99, "name": "bob", "display_name": "Bob"})()
    await MinutesButton(minutes_id, "ok").callback(stranger)
    assert "responsable" in stranger.response.sent[0]["content"] and channel.messages == []
    # Corriger et Rejeter ouvrent un formulaire.
    edit = FakeInteraction(ai_bot)
    await MinutesButton(minutes_id, "edit").callback(edit)
    assert edit.response.modal is not None and edit.response.modal.body.default.startswith("**Brouillon**")
    # Valider : publié dans le salon du compte rendu officiel, sans mention.
    ok = FakeInteraction(ai_bot)
    await MinutesButton(minutes_id, "ok").callback(ok)
    assert "publié" in ok.response.sent[0]["content"]
    assert "validé par Alice" in channel.messages[0][0] and "Brouillon" in channel.messages[1][0]
    assert ai_bot.ai_minutes_repo.get(minutes_id).status == "published"
    assert await publish(ai_bot, minutes_id) == "Ce compte rendu n'est pas (ou plus) prêt à être publié."


def test_prompts_forbid_invented_progress_and_off_topic_suggestions():
    # Constaté avec Qwen sur Ethan (08/12) : avancement du projet inventé, suggestions absurdes hors sujet.
    from src.services.ai_assistant import ASK_SYSTEM, DISCUSS_SYSTEM

    assert "ne connais PAS l'avancement" in DISCUSS_SYSTEM and "Pas de relance" in DISCUSS_SYSTEM
    assert "ne concerne pas le projet" in ASK_SYSTEM

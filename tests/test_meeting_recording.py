"""Enregistrement vocal des réunions (1.18.0) : réglages, migration v17, règles, pont vocal, segments.

Aucun Discord réel ni audio : le moteur vocal est simulé par un client WebSocket local.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import aiohttp
import discord
import pytest

from src.config import Settings
from src.config.settings import SECRET_ENV_VARS
from src.database.connection import MIGRATIONS
from src.database.meeting_recordings import MeetingRecordingRepository
from src.database.meetings import MeetingRepository
from src.discord_bot.bot import SaeBot
from src.discord_bot.meeting_voice import MeetingVoice, RecordingOptOutButton
from src.meeting_voice.bridge import PROTOCOL_VERSION, BridgeServer
from src.services.meeting_recording import MeetingRecordingService, render_transcript
from src.services.meetings import Actor, MeetingError, MeetingService, PermissionDenied

TOKEN = "jeton-de-test-du-pont-vocal-0123456789abcdef"
ADMIN = Actor(1, "Admin", True, 42)
LEADER = Actor(2, "Léa", False, 42)
MEMBER = Actor(3, "Bob", False, 42)
SEGMENT = {"seq": 1, "user_id": "3", "started_at": "2026-12-07T10:00:00.250Z", "duration_ms": 1800, "lang": "fr",
           "text": "On garde la démo pour vendredi."}


def settings(**env: str) -> Settings:
    return Settings.from_env({"DISCORD_GUILD_ID": "42", **env}, require_token=False)


@pytest.fixture
def services(db):
    meetings = MeetingService(MeetingRepository(db))
    recordings = MeetingRecordingService(MeetingRecordingRepository(db), meetings)
    meeting_id = meetings.repo.create(title="Point sprint", description="", objectives="", leader=LEADER.ref,
                                      participants=[MEMBER.ref], steps=["Bilan"], planned_minutes=None,
                                      channel_id=None, created_by=ADMIN.ref, guild_id=42)
    return SimpleNamespace(meetings=meetings, recordings=recordings, meeting_id=meeting_id,
                           detail=lambda: meetings.get(meeting_id, 42))


# --- Réglages ---------------------------------------------------------------------------


def test_disabled_by_default_without_error():
    s = settings()
    assert not s.meeting_voice_enabled and s.meeting_voice_error is None and s.meeting_voice_token == ""
    assert ("Enregistrement des réunions", "désactivée (MEETING_VOICE_ENABLED=false)") in s.feature_summary()


def test_enabled_with_a_long_token_and_never_shown():
    s = settings(MEETING_VOICE_ENABLED="true", MEETING_VOICE_TOKEN=TOKEN)
    assert s.meeting_voice_enabled and s.meeting_voice_port == 8095 and s.meeting_voice_host == "127.0.0.1"
    assert TOKEN not in repr(s) and TOKEN not in str(s.feature_summary())
    assert "MEETING_VOICE_TOKEN" in SECRET_ENV_VARS


@pytest.mark.parametrize("host", ["100.64.0.1", "100.127.255.254", "::1"])
def test_local_or_tailscale_hosts_are_accepted(host):
    assert settings(MEETING_VOICE_ENABLED="true", MEETING_VOICE_TOKEN=TOKEN, MEETING_VOICE_HOST=host).meeting_voice_enabled


@pytest.mark.parametrize(
    "env, words",
    [
        ({"MEETING_VOICE_HOST": "0.0.0.0"}, "jamais exposé"),
        ({"MEETING_VOICE_HOST": "100.128.0.1"}, "jamais exposé"),
        ({"MEETING_VOICE_TOKEN": "court"}, "trop court"),
        ({"MEETING_VOICE_PORT": "99999"}, "MEETING_VOICE_PORT"),
        ({"MEETING_VOICE_TOKEN": TOKEN, "GITHUB_SYNC_TOKEN": TOKEN}, "différent des autres secrets"),
    ],
)
def test_invalid_settings_disable_only_the_recording(env, words):
    s = settings(**{"MEETING_VOICE_ENABLED": "true", "MEETING_VOICE_TOKEN": TOKEN, **env})
    assert not s.meeting_voice_enabled and s.meeting_voice_token == ""
    assert words in (s.meeting_voice_error or "")


def test_port_already_used_by_project_reception_is_refused():
    s = settings(MEETING_VOICE_ENABLED="true", MEETING_VOICE_TOKEN=TOKEN, MEETING_VOICE_PORT="8090", PROJECTS_HTTP_ENABLED="true")
    assert "PROJECTS_HTTP_PORT" in (s.meeting_voice_error or "")


def test_migration_v17_only_creates_tables():
    script = MIGRATIONS[16].upper()
    assert "CREATE TABLE MEETING_RECORDINGS" in script and "CREATE TABLE MEETING_TRANSCRIPT_SEGMENTS" in script
    for forbidden in ("DROP ", "DELETE ", "UPDATE ", "ALTER "):
        assert forbidden not in script


# --- Règles -----------------------------------------------------------------------------------


def test_only_an_admin_can_start_and_only_one_at_a_time(services):
    with pytest.raises(PermissionDenied):
        services.recordings.begin(services.detail(), LEADER, 77)
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    assert rec.status == "starting" and rec.voice_channel_id == 77 and rec.guild_id == 42
    with pytest.raises(MeetingError, match="déjà en cours"):
        services.recordings.begin(services.detail(), ADMIN, 77)
    assert services.recordings.confirm_started(rec.id) and services.recordings.get(rec.id).status == "recording"
    log = [entry.action for entry in services.meetings.repo.log(services.meeting_id)]
    assert "enregistrement lancé" in log


def test_closed_meeting_cannot_be_recorded(services):
    services.meetings.cancel(services.meeting_id, ADMIN)
    with pytest.raises(MeetingError, match="annulée"):
        services.recordings.begin(services.detail(), ADMIN, 77)


def test_leader_or_admin_stops_others_cannot(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    with pytest.raises(PermissionDenied):
        services.recordings.stop(rec, MEMBER)
    assert services.recordings.stop(rec, LEADER).status == "stopped"
    with pytest.raises(MeetingError, match="déjà terminé"):
        services.recordings.stop(rec, ADMIN)


def test_segments_are_idempotent_validated_and_respect_optouts(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    add = services.recordings.add_segment
    assert add(rec.id, SEGMENT, "Bob") and add(rec.id, SEGMENT, "Bob")  # renvoi après coupure : acquitté, pas doublé
    assert services.recordings.repo.segment_count(rec.id) == 1
    assert services.recordings.repo.segments(rec.id)[0].started_at == "2026-12-07 10:00:00.250"
    assert not add(rec.id, {**SEGMENT, "seq": "x"}, "Bob")
    assert not add(rec.id, {**SEGMENT, "seq": 2, "text": "a" * 5000}, "Bob")
    assert not add(rec.id, {**SEGMENT, "seq": 2, "started_at": "hier"}, "Bob")
    services.recordings.set_optout(rec.id, 3, True)
    assert add(rec.id, {**SEGMENT, "seq": 3}, "Bob")  # acquitté pour que le moteur l'oublie…
    assert services.recordings.repo.segment_count(rec.id) == 1  # … mais jamais gardé
    services.recordings.set_optout(rec.id, 3, False)
    assert add(rec.id, {**SEGMENT, "seq": 4}, "Bob") and services.recordings.repo.segment_count(rec.id) == 2


def test_optout_refused_once_the_recording_is_over(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.end(rec.id, "stopped", "salon vocal vide")
    with pytest.raises(MeetingError, match="terminé"):
        services.recordings.set_optout(rec.id, 3, True)


def test_transcript_visible_to_leader_and_admin_only(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.add_segment(rec.id, SEGMENT, "Bob")
    with pytest.raises(PermissionDenied):
        services.recordings.transcripts(services.detail(), MEMBER)
    transcripts = services.recordings.transcripts(services.detail(), LEADER)
    text = render_transcript(services.detail(), transcripts)
    assert "[10:00:00] Bob : On garde la démo pour vendredi." in text and "aucun audio" in text


def test_delete_transcript_admin_only_after_the_end_and_traced(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.add_segment(rec.id, SEGMENT, "Bob")
    with pytest.raises(PermissionDenied):
        services.recordings.ensure_can_delete(services.detail(), LEADER)
    with pytest.raises(MeetingError, match="Arrêtez d'abord"):
        services.recordings.ensure_can_delete(services.detail(), ADMIN)
    services.recordings.stop(rec, ADMIN)
    assert services.recordings.delete_transcripts(services.detail(), ADMIN) == 1
    assert services.recordings.repo.segment_count(rec.id) == 0
    after = services.recordings.get(rec.id)
    assert after.transcript_deleted_by == ADMIN.user_id and after.transcript_deleted_at
    services.recordings.add_segment(rec.id, {**SEGMENT, "seq": 9}, "Bob")  # segment en retard après la suppression
    assert services.recordings.repo.segment_count(rec.id) == 0
    with pytest.raises(MeetingError, match="aucune transcription"):
        services.recordings.ensure_can_delete(services.detail(), ADMIN)
    assert "transcription supprimée" in [e.action for e in services.meetings.repo.log(services.meeting_id)]


def test_leftover_recordings_are_interrupted_at_startup(services):
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    assert [r.id for r in services.recordings.interrupt_leftovers()] == [rec.id]
    assert services.recordings.get(rec.id).status == "interrupted" and services.recordings.active() is None


# --- Pont vocal (moteur simulé) -----------------------------------------------------------------


class Inbox:
    def __init__(self) -> None:
        self.messages: asyncio.Queue[dict] = asyncio.Queue()
        self.hellos: list[dict] = []

    async def on_message(self, msg: dict) -> None:
        await self.messages.put(msg)

    async def on_connected(self, hello: dict) -> None:
        self.hellos.append(hello)


@pytest.fixture
async def bridge(unused_tcp_port):
    inbox = Inbox()
    server = BridgeServer(host="127.0.0.1", port=unused_tcp_port, token=TOKEN, on_message=inbox.on_message,
                          on_engine_connected=inbox.on_connected)
    assert await server.start()
    async with aiohttp.ClientSession() as session:
        yield SimpleNamespace(server=server, inbox=inbox, session=session, url=f"http://127.0.0.1:{unused_tcp_port}/voice-bridge")
    await server.stop()


async def hello(bridge, **fields):
    ws = await bridge.session.ws_connect(bridge.url)
    await ws.send_str(json.dumps({"t": "hello", "token": TOKEN, "protocol": PROTOCOL_VERSION, "engine_id": "test",
                                  "active_guilds": [], **fields}))
    return ws


@pytest.mark.parametrize("fields, code", [({"token": "x" * 48}, 4003), ({"protocol": 0}, 4004)])
async def test_bridge_refuses_bad_token_or_protocol(bridge, fields, code):
    ws = await hello(bridge, **fields)
    await ws.receive(timeout=5)
    assert ws.closed and ws.close_code == code and not bridge.server.connected
    assert bridge.server.stats["rejected"] == 1


async def test_bridge_relays_messages_and_keeps_only_the_newest_engine(bridge):
    ws = await hello(bridge)
    welcome = json.loads((await ws.receive(timeout=5)).data)
    assert welcome["t"] == "welcome" and welcome["protocol"] == PROTOCOL_VERSION
    await ws.send_str(json.dumps({"t": "ready", "guild_id": "42"}))
    assert (await asyncio.wait_for(bridge.inbox.messages.get(), 5))["t"] == "ready"
    assert bridge.inbox.hellos and "token" not in bridge.inbox.hellos[0]  # le jeton ne circule pas plus loin
    assert await bridge.server.send({"t": "leave", "guild_id": "42"})
    assert json.loads((await ws.receive(timeout=5)).data)["t"] == "leave"
    second = await hello(bridge)
    await ws.receive(timeout=5)
    assert ws.close_code == 4002
    await second.close()


# --- Chef d'orchestre : segments et op 4 -----------------------------------------------------


class FakeBridge:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.connected = True

    async def send(self, msg: dict) -> bool:
        self.sent.append(msg)
        return True


class FakeDmUser:
    def __init__(self, user_id: int, *, closed: bool = False) -> None:
        self.id, self.closed, self.sent = user_id, closed, []

    async def send(self, content=None, **kwargs):
        if self.closed:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Cannot send messages to this user")
        assert kwargs.get("allowed_mentions") is not None
        self.sent.append({"content": content, **kwargs})


def voice_for(services, guild=None, users=None) -> tuple[MeetingVoice, FakeBridge]:
    users = users or {}
    bot = SimpleNamespace(get_guild=lambda gid: guild if guild and gid == guild.id else None, user=None,
                          get_user=users.get, get_cog=lambda name: None)
    voice = MeetingVoice(bot, services.recordings, host="127.0.0.1", port=1, token=TOKEN)  # type: ignore[arg-type]
    fake = FakeBridge()
    voice.bridge = fake  # type: ignore[assignment]
    return voice, fake


async def test_segment_saved_then_acknowledged_invalid_ones_never(services):
    guild = SimpleNamespace(id=42, get_member=lambda uid: SimpleNamespace(display_name="Bob") if uid == 3 else None)
    voice, fake = voice_for(services, guild)
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    await voice.on_engine_message({"t": "segment", "recording_id": rec.id, **SEGMENT})
    assert fake.sent == [{"t": "segment_ack", "recording_id": rec.id, "seq": 1}]
    assert services.recordings.repo.segments(rec.id)[0].speaker_name == "Bob"
    await voice.on_engine_message({"t": "segment", "recording_id": rec.id, **SEGMENT, "seq": 2, "user_id": "123456789"})
    assert services.recordings.repo.segments(rec.id)[1].speaker_name == "membre …6789"
    await voice.on_engine_message({"t": "segment", "recording_id": 999, **SEGMENT})
    await voice.on_engine_message({"t": "segment", "recording_id": rec.id, **SEGMENT, "started_at": None})
    assert len(fake.sent) == 2 and voice.segments == {"saved": 2, "invalid": 2}


async def test_engine_op4_limited_to_the_recording_channel(services):
    calls = []

    async def change_voice_state(**kwargs):
        calls.append(kwargs)

    guild = SimpleNamespace(id=42, change_voice_state=change_voice_state)
    voice, _ = voice_for(services, guild)
    await voice.forward_gateway({"op": 4, "d": {"guild_id": "42", "channel_id": "77"}})
    assert calls == []  # aucun enregistrement en cours : refusé
    services.recordings.begin(services.detail(), ADMIN, 77)
    await voice.forward_gateway({"op": 4, "d": {"guild_id": "42", "channel_id": "78"}})
    await voice.forward_gateway({"op": 4, "d": {"guild_id": "43", "channel_id": "77"}})
    await voice.forward_gateway({"op": 2, "d": {"guild_id": "42", "channel_id": "77"}})
    await voice.forward_gateway({"op": 4, "d": {"guild_id": "42", "channel_id": "77", "self_mute": True}})
    await voice.forward_gateway({"op": 4, "d": {"guild_id": "42", "channel_id": None}})
    assert len(calls) == 2 and calls[0]["channel"].id == 77 and calls[0]["self_mute"] and calls[1]["channel"] is None
    assert voice.gateway_ops == {"accepted": 2, "refused": 4}


async def test_engine_back_without_recording_is_told_to_leave(services):
    voice, fake = voice_for(services)
    await voice.on_engine_connected({"active_guilds": ["42"]})
    assert fake.sent == [{"t": "leave", "guild_id": "42"}]


# --- Transcription en message privé (1.19.0) ------------------------------------------------


async def wait_tasks() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_transcript_sent_once_by_private_message_when_the_engine_is_done(services):
    users = {1: FakeDmUser(1), 2: FakeDmUser(2)}
    voice, fake = voice_for(services, users=users)
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.add_segment(rec.id, SEGMENT, "Bob")
    await voice.on_engine_message({"t": "recording_done", "recording_id": rec.id})
    await wait_tasks()
    assert fake.sent == [{"t": "done_ack", "recording_id": rec.id}]
    assert not users[1].sent  # encore en cours : rien n'est envoyé
    services.recordings.end(rec.id, "stopped", "test")
    await voice.on_engine_message({"t": "recording_done", "recording_id": rec.id})
    await wait_tasks()
    # Lanceur (admin) et responsable de la réunion : un fichier chacun, avec le texte.
    for user in users.values():
        assert len(user.sent) == 1 and "1 prise(s) de parole" in user.sent[0]["content"]
        assert "On garde la démo" in user.sent[0]["file"].fp.getvalue().decode()
    await voice.on_engine_message({"t": "recording_done", "recording_id": rec.id})  # renvoi après une coupure
    await wait_tasks()
    assert all(len(user.sent) == 1 for user in users.values())
    assert services.recordings.get(rec.id).transcript_sent_at is not None


async def test_closed_private_messages_do_not_block_the_others(services):
    users = {1: FakeDmUser(1, closed=True), 2: FakeDmUser(2)}
    voice, _ = voice_for(services, users=users)
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.end(rec.id, "stopped", "test")
    assert await voice.deliver_transcript(rec.id) == 1
    assert "aucune parole" in users[2].sent[0]["content"] and "file" not in users[2].sent[0]
    assert await voice.deliver_transcript(rec.id) == 0  # une seule fois


async def test_deleted_transcript_is_never_sent(services):
    users = {1: FakeDmUser(1), 2: FakeDmUser(2)}
    voice, _ = voice_for(services, users=users)
    rec = services.recordings.begin(services.detail(), ADMIN, 77)
    services.recordings.add_segment(rec.id, SEGMENT, "Bob")
    services.recordings.end(rec.id, "stopped", "test")
    services.recordings.delete_transcripts(services.detail(), ADMIN)
    assert await voice.deliver_transcript(rec.id) == 0 and not users[1].sent


def test_migration_v18_only_adds_a_column():
    assert MIGRATIONS[17].strip() == "ALTER TABLE meeting_recordings ADD COLUMN transcript_sent_at TEXT;"


# --- Intégration au bot ----------------------------------------------------------------------


def test_optout_button_ids_are_stable():
    off, on = RecordingOptOutButton(5, "off"), RecordingOptOutButton(5, "on")
    assert off.item.custom_id == "samae:rec:5:off" and on.item.custom_id == "samae:rec:5:on"
    assert off.item.label == "Ne pas m'enregistrer"


async def test_bot_starts_and_stops_the_bridge(db, unused_tcp_port):
    instance = SaeBot(settings(MEETING_VOICE_ENABLED="true", MEETING_VOICE_TOKEN=TOKEN,
                               MEETING_VOICE_PORT=str(unused_tcp_port)), db)
    try:
        await instance.start_meeting_voice()
        assert instance.meeting_voice is not None and instance.meeting_voice_error is None
    finally:
        await instance.close()
    assert instance.meeting_voice is None


async def test_bot_without_recording_settings_stays_up(db):
    instance = SaeBot(settings(MEETING_VOICE_ENABLED="true", MEETING_VOICE_HOST="0.0.0.0", MEETING_VOICE_TOKEN=TOKEN), db)
    try:
        await instance.start_meeting_voice()
        assert instance.meeting_voice is None and "jamais exposé" in (instance.meeting_voice_error or "")
    finally:
        await instance.close()

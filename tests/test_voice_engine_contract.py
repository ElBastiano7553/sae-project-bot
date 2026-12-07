"""Contrat du protocole du pont : le VRAI moteur vocal (Node, voice-engine/) contre le VRAI pont de Samae.

Sans Discord ni transcription (ENGINE_STT_ENABLED=false) : hello avec le jeton et la même version du protocole,
join → l'adaptateur personnalisé renvoie un op 4 par le pont, leave → op 4 de départ puis « recording_done »,
« done_ack » arrête les renvois, coupure du pont → reconnexion automatique. Aucun token Discord n'est utilisé.

Ignoré si Node.js ou les dépendances du moteur (npm ci dans voice-engine/) sont absents.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import shutil
from pathlib import Path

import pytest

from src.meeting_voice.bridge import PROTOCOL_VERSION, BridgeServer

ENGINE = Path(__file__).resolve().parent.parent / "voice-engine"
TSX = ENGINE / "node_modules" / "tsx"
NODE = shutil.which("node")
GUILD, CHANNEL, BOT_USER = "100000000000000001", "100000000000000002", "100000000000000003"


def test_protocol_version_is_the_same_on_both_sides():
    source = (ENGINE / "src" / "engine.ts").read_text(encoding="utf-8")
    match = re.search(r"export const PROTOCOL_VERSION = (\d+);", source)
    assert match and int(match.group(1)) == PROTOCOL_VERSION


def test_engine_never_reads_a_discord_token():
    sources = "".join(p.read_text(encoding="utf-8") for p in (ENGINE / "src").rglob("*.ts"))
    assert not re.search(r"from ['\"]discord\.js['\"]", sources)  # aucun client gateway
    assert not re.search(r"process\.env\.DISCORD|['\"]DISCORD_", sources)  # seules les clés ENGINE_* sont lues
    package = (ENGINE / "package.json").read_text(encoding="utf-8")
    assert '"discord.js"' not in package


class Inbox:
    def __init__(self) -> None:
        self.messages: asyncio.Queue[dict] = asyncio.Queue()
        self.hellos: list[dict] = []

    async def on_message(self, msg: dict) -> None:
        await self.messages.put(msg)

    async def on_connected(self, hello: dict) -> None:
        self.hellos.append(hello)

    async def expect(self, kind: str, timeout: float = 10) -> dict:
        async def wait() -> dict:
            while True:
                msg = await self.messages.get()
                if msg.get("t") == kind:
                    return msg
        return await asyncio.wait_for(wait(), timeout)


async def wait_until(condition, timeout: float = 15) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.05)
    await asyncio.wait_for(poll(), timeout)


@pytest.mark.skipif(NODE is None or not TSX.exists(),
                    reason="Node.js ou les dépendances du moteur vocal (npm ci dans voice-engine/) sont absents")
async def test_real_engine_against_the_real_bridge(unused_tcp_port):
    token = secrets.token_urlsafe(48)
    inbox = Inbox()
    server = BridgeServer(host="127.0.0.1", port=unused_tcp_port, token=token, on_message=inbox.on_message,
                          on_engine_connected=inbox.on_connected)
    assert await server.start()
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("ENGINE_")},
           "ENGINE_ENV_FILE": str(ENGINE / "absent.env"),
           "ENGINE_BRIDGE_URL": f"ws://127.0.0.1:{unused_tcp_port}/voice-bridge",
           "ENGINE_BRIDGE_TOKEN": token, "ENGINE_STT_ENABLED": "false"}
    # node directement (pas le script tsx.cmd) : un seul processus, arrêté à coup sûr à la fin du test.
    engine = await asyncio.create_subprocess_exec(
        NODE, "--import", "tsx", "src/engine.ts", cwd=str(ENGINE), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        await wait_until(lambda: server.connected and inbox.hellos, timeout=30)
        hello = inbox.hellos[0]
        assert hello["protocol"] == PROTOCOL_VERSION and "token" not in hello and hello["active_guilds"] == []

        # join : @discordjs/voice demande à rejoindre le salon par un op 4 relayé à Samae.
        await server.send({"t": "join", "recording_id": 7, "guild_id": GUILD, "channel_id": CHANNEL,
                           "bot_user_id": BOT_USER, "self_mute": True, "self_deaf": False, "optout": [], "members": []})
        op4 = (await inbox.expect("gateway"))["d"]
        assert op4["op"] == 4 and op4["d"]["guild_id"] == GUILD and op4["d"]["channel_id"] == CHANNEL

        # leave : op 4 de départ, puis fin de la transcription annoncée (rien en attente sans STT).
        await server.send({"t": "leave", "guild_id": GUILD})
        done = await inbox.expect("recording_done")
        assert done["recording_id"] == 7

        # Sans accusé, la fin est renvoyée après une coupure du pont ; avec « done_ack », plus jamais.
        assert await server.drop_engine("test")
        await wait_until(lambda: server.connected and len(inbox.hellos) >= 2)
        assert (await inbox.expect("recording_done"))["recording_id"] == 7
        await server.send({"t": "done_ack", "recording_id": 7})
        await server.send({"t": "metrics_request"})
        metrics = await inbox.expect("metrics")
        assert metrics["bridge"]["pending_segments"] == 0
        assert await server.drop_engine("test")
        await wait_until(lambda: server.connected and len(inbox.hellos) >= 3)
        await server.send({"t": "metrics_request"})
        await inbox.expect("metrics")
        while not inbox.messages.empty():
            assert inbox.messages.get_nowait().get("t") != "recording_done"
    finally:
        engine.terminate()
        try:
            output, _ = await asyncio.wait_for(engine.communicate(), 10)
        except asyncio.TimeoutError:
            engine.kill()
            output = b""
        await server.stop()
    log = output.decode("utf-8", "replace")
    assert token not in log  # jamais le jeton du pont dans le journal du moteur

"""Serveur du pont vocal (1.18.0), sans aucune dépendance à Discord. Validé en phase 0 (bot de test, 7/12/2026).

Samae garde l'UNIQUE connexion Gateway du bot. Le moteur vocal (Node, @discordjs/voice, sur le PC de
l'équipe) ouvre lui-même une liaison WebSocket vers ce pont : aucun port n'est ouvert sur le PC, et le
pont n'écoute que sur une adresse locale ou Tailscale (réglages MEETING_VOICE_*). Samae relaie au moteur
les événements VOICE_STATE / VOICE_SERVER de sa session vocale (comme wavelink pour Lavalink) ; le moteur
fait l'audio, la transcription locale, et ne renvoie que du texte. Aucun audio ne transite par le pont.

Protocole (JSON, un objet par message, champ « t ») :
  moteur → pont : hello {token, protocol, engine_id, active_guilds[]}, gateway {d: op 4},
                  ready / disconnected {guild_id}, segment {recording_id, seq, user_id, started_at,
                  duration_ms, lang, text}, metrics {...}, log {text}
  pont → moteur : welcome {bridge_id, protocol}, join {...}, leave {guild_id}, voice_state {d},
                  voice_server {d}, consent {user_id, granted}, members {...}, segment_ack {recording_id, seq},
                  metrics_request {}
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import WSMsgType, web

log = logging.getLogger(__name__)

# 2 (1.19.0) : « recording_done » (moteur → Samae) et « done_ack » (Samae → moteur) annoncent la fin de la
# transcription d'un enregistrement ; Samae envoie alors le texte en message privé.
PROTOCOL_VERSION = 2
PATH = "/voice-bridge"
HELLO_TIMEOUT_S = 5
MAX_MESSAGE_BYTES = 256 * 1024
HEARTBEAT_S = 15
# Codes de fermeture (plage privée 4000-4999).
CLOSE_DROPPED, CLOSE_REPLACED, CLOSE_REFUSED, CLOSE_BAD_PROTOCOL = 4001, 4002, 4003, 4004

Handler = Callable[[dict[str, Any]], Awaitable[None]]


class BridgeServer:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        token: str,
        on_message: Handler,
        on_engine_connected: Handler | None = None,
        on_engine_lost: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if len(token) < 32:
            raise ValueError("jeton du pont vocal trop court (32 caractères minimum)")
        self.host, self.port = host, port
        self._token = token.encode()
        self._on_message = on_message
        self._on_connected = on_engine_connected
        self._on_lost = on_engine_lost
        self.bridge_id = secrets.token_hex(4)  # change à chaque démarrage du pont
        self._ws: web.WebSocketResponse | None = None
        self._runner: web.AppRunner | None = None
        self._tasks: set[asyncio.Task] = set()
        self.error: str | None = None
        self.stats: dict[str, Any] = {"connections": 0, "rejected": 0, "drops": 0, "last_lost_at": None}

    # --- Cycle de vie ---------------------------------------------------------------

    async def start(self) -> bool:
        app = web.Application(client_max_size=MAX_MESSAGE_BYTES)
        app.router.add_get(PATH, self._handle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, self.host, self.port).start()
        except OSError as exc:
            self.error = f"le port {self.port} n'a pas pu être ouvert ({exc.strerror or type(exc).__name__})"
            log.error("Pont vocal désactivé : %s", self.error)
            await self._runner.cleanup()
            self._runner = None
            return False
        log.info("Pont vocal en écoute sur %s:%s", self.host, self.port)
        return True

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._ws is not None and not self._ws.closed:
            await self._ws.close(code=1001, message=b"arret de Samae")
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def send(self, msg: dict[str, Any]) -> bool:
        ws = self._ws
        if ws is None or ws.closed:
            return False
        try:
            await ws.send_str(json.dumps(msg))
            return True
        except (ConnectionResetError, RuntimeError):
            return False

    async def drop_engine(self, reason: str = "coupure demandée") -> bool:
        if self._ws is None or self._ws.closed:
            return False
        log.warning("Pont vocal : liaison coupée (%s)", reason)
        await self._ws.close(code=CLOSE_DROPPED, message=reason.encode()[:100])
        return True

    # --- Connexion du moteur --------------------------------------------------------

    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, max_msg_size=MAX_MESSAGE_BYTES)
        await ws.prepare(request)
        try:
            first = await ws.receive(timeout=HELLO_TIMEOUT_S)
        except asyncio.TimeoutError:
            return await self._refuse(ws, CLOSE_REFUSED, "pas de hello")
        hello = _parse(first)
        token = str(hello.get("token", "")).encode() if hello else b""
        if not hello or hello.get("t") != "hello" or not hmac.compare_digest(token, self._token):
            return await self._refuse(ws, CLOSE_REFUSED, "jeton invalide")
        if hello.get("protocol") != PROTOCOL_VERSION:
            return await self._refuse(ws, CLOSE_BAD_PROTOCOL, f"version du protocole {hello.get('protocol')!r}, attendue {PROTOCOL_VERSION}")

        if self._ws is not None and not self._ws.closed:  # un seul moteur à la fois : le plus récent gagne
            log.warning("Pont vocal : un autre moteur était connecté, ancienne liaison fermée")
            await self._ws.close(code=CLOSE_REPLACED, message=b"remplace")
        self._ws = ws
        self.stats["connections"] += 1
        hello.pop("token", None)
        log.info("Pont vocal : moteur connecté (moteur %s, connexions vocales actives : %d)",
                 str(hello.get("engine_id"))[:16], len(hello.get("active_guilds") or []))
        await self.send({"t": "welcome", "bridge_id": self.bridge_id, "protocol": PROTOCOL_VERSION})
        if self._on_connected:
            # Tâche séparée : la reprise attend des messages du moteur (op 4, ready) que cette boucle doit lire
            # (phase 0 : l'attendre ici bloquait la lecture 30 s).
            task = asyncio.create_task(self._on_connected(hello), name="meeting-voice-connected")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    data = _parse(msg)
                    if data is None:
                        log.warning("Pont vocal : message illisible ignoré")
                        continue
                    try:
                        await self._on_message(data)
                    except Exception:
                        log.exception("Pont vocal : erreur en traitant un message du moteur (%s)", str(data.get("t"))[:20])
                elif msg.type == WSMsgType.ERROR:
                    log.warning("Pont vocal : erreur WebSocket (%s)", type(ws.exception()).__name__)
        finally:
            if self._ws is ws:
                self._ws = None
                self.stats["drops"] += 1
                self.stats["last_lost_at"] = time.monotonic()
                log.warning("Pont vocal : liaison avec le moteur perdue (code %s)", ws.close_code)
                if self._on_lost:
                    await self._on_lost()
        return ws

    async def _refuse(self, ws: web.WebSocketResponse, code: int, why: str) -> web.WebSocketResponse:
        self.stats["rejected"] += 1
        log.warning("Pont vocal : connexion refusée (%s)", why)
        await ws.close(code=code, message=why.encode()[:100])
        return ws


def _parse(msg: Any) -> dict[str, Any] | None:
    if getattr(msg, "type", None) != WSMsgType.TEXT:
        return None
    try:
        data = json.loads(msg.data)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None

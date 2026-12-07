"""Enregistrement vocal des réunions (1.18.0), côté Discord : VoiceProtocol relais, bouton de refus, chef d'orchestre.

Samae ne fait AUCUN audio : son ``BridgeVoiceProtocol`` relaie la session vocale (VOICE_STATE /
VOICE_SERVER) au moteur vocal (voice-engine/, à côté de Samae sur le serveur) par le pont (``src.meeting_voice.bridge``), qui se connecte à la
voix, transcrit chaque personne séparément (faster-whisper, sur le PC) et ne renvoie que le texte.
Architecture validée en phase 0 (bot de test, 7/12/2026 : DAVE, flux séparés, reconnexions).

Règles (services.meeting_recording) : lancement par un administrateur = accord pour la réunion ;
annonce + avis aux arrivants + bouton « Ne pas m'enregistrer » ; bots jamais écoutés ; aucun audio conservé.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from typing import TYPE_CHECKING, Any

import discord

from src.database.meeting_recordings import Recording
from src.database.meetings import MeetingDetail
from src.meeting_voice.bridge import BridgeServer
from src.services.meeting_recording import MeetingRecordingService, render_transcript
from src.services.meetings import Actor, MeetingError

if TYPE_CHECKING:
    from src.discord_bot.bot import SaeBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
CONNECT_TIMEOUT_S = 30
RESUME_TIMEOUT_S = 30
# Salon vocal sans personne (hors bots) : arrêt automatique après ce délai (le temps d'une reconnexion).
EMPTY_GRACE_S = 60
# Moteur vocal injoignable pendant un enregistrement : arrêt (en échec) après ce délai.
ENGINE_LOST_GRACE_S = 300
# Transcription en message privé : envoyée dès que le moteur annonce la fin (« recording_done ») ; à défaut
# (moteur arrêté pendant la transcription), ce délai après la fin de l'enregistrement, avec le texte reçu.
DELIVERY_FALLBACK_S = 1800

ANNOUNCE = (
    "🔴 **Enregistrement de la réunion {label} lancé** par {starter} (administrateur) : les voix de ce salon sont "
    "transcrites **localement**, sur le PC de l'équipe (aucun service externe).\n"
    "• Aucun audio n'est conservé ; seul le texte transcrit est gardé, visible par le responsable de la réunion "
    "et les administrateurs, qui peuvent le supprimer.\n"
    "• Pour ne pas être enregistré, cliquez sur « Ne pas m'enregistrer » (ou quittez le salon). Les bots ne sont jamais écoutés."
)
LATE_NOTICE = "🔴 Enregistrement en cours dans ce salon (transcription locale, aucun audio conservé). Pour ne pas être enregistré :"
STOPPED = "⏹️ Enregistrement de la réunion terminé ({reason})."
DELIVERY = ("📄 Transcription de la réunion {label} : {count} prise(s) de parole. Document réservé au responsable de "
            "la réunion et aux administrateurs : ne le partagez pas sans l'accord des participants.")
DELIVERY_EMPTY = "📄 Enregistrement de la réunion {label} terminé : aucune parole n'a été transcrite."


# --- Bouton persistant « Ne pas m'enregistrer » / « Annuler mon refus » -------------------------


class RecordingOptOutButton(discord.ui.DynamicItem[discord.ui.Button], template=r"samae:rec:(?P<id>\d+):(?P<choice>off|on)"):
    def __init__(self, recording_id: int, choice: str) -> None:
        refused = choice == "off"
        super().__init__(
            discord.ui.Button(
                label="Ne pas m'enregistrer" if refused else "Annuler mon refus",
                emoji="🚫" if refused else None,
                style=discord.ButtonStyle.secondary,
                custom_id=f"samae:rec:{recording_id}:{choice}",
            )
        )
        self.recording_id = recording_id
        self.choice = choice

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]), match["choice"])

    async def callback(self, interaction: discord.Interaction) -> None:
        voice: MeetingVoice | None = getattr(interaction.client, "meeting_voice", None)
        refused = self.choice == "off"
        try:
            if voice is None:
                raise MeetingError("L'enregistrement des réunions est désactivé : rien n'est écouté.")
            await voice.set_optout(self.recording_id, interaction.user.id, refused)
        except MeetingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        except Exception:
            log.exception("Bouton de refus de l'enregistrement %s", self.recording_id)
            await interaction.response.send_message(
                "Votre choix n'a pas pu être enregistré à cause d'une erreur inattendue : quittez le salon vocal "
                "pour être sûr de ne pas être enregistré, et prévenez un administrateur.", ephemeral=True)
            return
        text = ("🚫 C'est noté : votre voix n'est plus écoutée pour cet enregistrement." if refused else
                "✅ Votre voix est de nouveau transcrite (texte seulement, aucun audio conservé).")
        await interaction.response.send_message(text, ephemeral=True)


class RecordingStopButton(discord.ui.DynamicItem[discord.ui.Button], template=r"samae:rec:(?P<id>\d+):stop"):
    """Bouton « Arrêter l'enregistrement » de l'annonce : responsable de la réunion ou administrateur (vérifié au clic)."""

    def __init__(self, recording_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Arrêter l'enregistrement",
                emoji="⏹️",
                style=discord.ButtonStyle.danger,
                custom_id=f"samae:rec:{recording_id}:stop",
            )
        )
        self.recording_id = recording_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        recordings: MeetingRecordingService = interaction.client.meeting_recordings  # type: ignore[attr-defined]
        recording = recordings.get(self.recording_id)
        cog = interaction.client.get_cog("MeetingsCog")  # type: ignore[attr-defined]
        if recording is None or not recording.active or cog is None:
            await interaction.response.send_message("Cet enregistrement est déjà terminé.", ephemeral=True)
            return
        await cog.arreter_enregistrement(interaction, recording.meeting_id)


def optout_view(recording_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(RecordingOptOutButton(recording_id, "off"))
    view.add_item(RecordingOptOutButton(recording_id, "on"))
    view.add_item(RecordingStopButton(recording_id))
    return view


# --- VoiceProtocol : aucune connexion vocale ici, tout est relayé au moteur ------------------------


class BridgeVoiceProtocol(discord.VoiceProtocol):
    def __init__(self, client: SaeBot, channel: discord.abc.Connectable) -> None:  # type: ignore[override]
        super().__init__(client, channel)
        self.bot = client
        self.guild: discord.Guild = channel.guild  # type: ignore[attr-defined]
        self.ready = asyncio.Event()
        self.self_mute = True
        self.self_deaf = False
        self.resuming = False  # vrai pendant une reprise après redémarrage du moteur (ne pas se désinscrire)

    @property
    def voice(self) -> MeetingVoice:
        assert self.bot.meeting_voice is not None
        return self.bot.meeting_voice

    async def on_voice_state_update(self, data: dict[str, Any]) -> None:  # type: ignore[override]
        await self.voice.bridge.send({"t": "voice_state", "d": data})
        channel_id = data.get("channel_id")
        if self.resuming:
            return
        if channel_id is None:
            self.ready.clear()
            self.cleanup()
            await self.voice.on_protocol_left("Samae a quitté le salon vocal")
        elif int(channel_id) != self.channel.id:
            await self.voice.on_protocol_left("Samae a été déplacé dans un autre salon")

    async def on_voice_server_update(self, data: dict[str, Any]) -> None:  # type: ignore[override]
        await self.voice.bridge.send({"t": "voice_server", "d": data})  # le jeton vocal n'est jamais journalisé

    async def connect(self, *, timeout: float, reconnect: bool, self_deaf: bool = False,  # type: ignore[override]
                      self_mute: bool = False) -> None:
        if not self.voice.bridge.connected:
            raise MeetingError("Le moteur vocal n'est pas connecté.")
        self.self_mute, self.self_deaf = self_mute, self_deaf
        await self.voice.send_join(self)
        await asyncio.wait_for(self.ready.wait(), timeout)

    async def disconnect(self, *, force: bool = False) -> None:  # type: ignore[override]
        await self.voice.bridge.send({"t": "leave", "guild_id": str(self.guild.id)})
        try:
            await self.guild.change_voice_state(channel=None)
        finally:
            self.ready.clear()
            self.cleanup()


# --- Chef d'orchestre --------------------------------------------------------------------------


class MeetingVoice:
    """Relie le pont, le service et Discord. Un seul enregistrement à la fois (un seul moteur vocal)."""

    def __init__(self, bot: SaeBot, service: MeetingRecordingService, *, host: str, port: int, token: str) -> None:
        self.bot = bot
        self.service = service
        self.bridge = BridgeServer(host=host, port=port, token=token, on_message=self.on_engine_message,
                                   on_engine_connected=self.on_engine_connected, on_engine_lost=self.on_engine_lost)
        self.lock = asyncio.Lock()
        self.gateway_ops = {"accepted": 0, "refused": 0}
        self.segments = {"saved": 0, "invalid": 0}
        self._empty_task: asyncio.Task | None = None
        self._lost_task: asyncio.Task | None = None
        self._metrics: asyncio.Future[dict[str, Any]] | None = None
        self._deliveries: dict[int, asyncio.Task] = {}  # envois de secours programmés, par enregistrement

    async def start(self) -> bool:
        return await self.bridge.start()

    async def stop(self) -> None:
        """Arrêt de Samae : l'enregistrement en cours est interrompu proprement."""
        for task in (self._empty_task, self._lost_task, *self._deliveries.values()):
            if task is not None:
                task.cancel()
        recording = self.service.active()
        if recording is not None:
            await self.finish(recording, "interrupted", "arrêt de Samae")
        await self.bridge.stop()

    @property
    def engine_connected(self) -> bool:
        return self.bridge.connected

    # --- Lancement et arrêt ---------------------------------------------------------------

    def protocol(self, guild_id: int | None) -> BridgeVoiceProtocol | None:
        guild = self.bot.get_guild(guild_id) if guild_id else None
        vc = guild.voice_client if guild else None
        return vc if isinstance(vc, BridgeVoiceProtocol) else None

    async def begin(self, detail: MeetingDetail, actor: Actor, channel: discord.VoiceChannel, label: str) -> Recording:
        """Lance l'enregistrement : réserve, annonce dans le chat du salon vocal, puis connexion par le moteur."""
        if not self.engine_connected:
            raise MeetingError("Le moteur vocal n'est pas connecté : un administrateur du serveur doit le lancer "
                               "(bash deploy/voice-engine.sh demarrer), puis réessayez.")
        async with self.lock:
            if channel.guild.voice_client is not None:
                raise MeetingError("Samae est déjà connecté à un salon vocal de ce serveur.")
            recording = self.service.begin(detail, actor, channel.id)
            try:
                await channel.send(ANNOUNCE.format(label=label, starter=discord.utils.escape_markdown(actor.name)),
                                   view=optout_view(recording.id), allowed_mentions=NO_MENTIONS)
            except discord.HTTPException as exc:
                self.service.end(recording.id, "failed", "annonce impossible dans le chat du salon vocal")
                raise MeetingError("Samae ne peut pas écrire dans le chat de ce salon vocal : l'annonce est obligatoire, "
                                   "enregistrement annulé.") from exc
            try:
                await channel.connect(cls=BridgeVoiceProtocol, timeout=CONNECT_TIMEOUT_S, self_deaf=False, self_mute=True)
            except Exception as exc:
                log.warning("Connexion vocale de l'enregistrement %s impossible : %s", recording.id, type(exc).__name__)
                proto = self.protocol(channel.guild.id)
                if proto is not None:
                    await proto.disconnect()
                self.service.end(recording.id, "failed", "connexion vocale impossible")
                await self._notify(channel, "connexion vocale impossible")
                raise MeetingError("La connexion vocale n'a pas abouti (moteur ou Discord) : enregistrement annulé.") from exc
            self.service.confirm_started(recording.id)
            log.info("Enregistrement %s lancé (réunion %s) par l'administrateur %s", recording.id, detail.meeting.id, actor.user_id)
        await self.refresh_panel(detail.meeting.id)  # « Enregistrer » devient « Arrêter l'enregistrement »
        return self.service.get(recording.id) or recording

    async def stop_by(self, recording: Recording, actor: Actor) -> Recording:
        async with self.lock:
            done = self.service.stop(recording, actor)  # droits vérifiés avant de quitter le salon
            await self._leave(done, "arrêté par " + actor.name)
        return done

    async def finish(self, recording: Recording, status: str, reason: str) -> None:
        """Fin décidée par Samae (salon vide, réunion close, moteur perdu, arrêt)."""
        done = self.service.end(recording.id, status, reason)
        if done is not None:
            log.info("Enregistrement %s terminé : %s", recording.id, reason)
            await self._leave(done, reason)

    async def _leave(self, recording: Recording, reason: str) -> None:
        proto = self.protocol(recording.guild_id)
        if proto is not None:
            try:
                await proto.disconnect()
            except Exception:
                log.warning("Départ du salon vocal impossible (enregistrement %s)", recording.id, exc_info=True)
        channel = self.bot.get_channel(recording.voice_channel_id)
        await self._notify(channel, reason)
        await self.refresh_panel(recording.meeting_id)
        self._schedule_delivery(recording.id)

    # --- Transcription en message privé ---------------------------------------------------

    def _schedule_delivery(self, recording_id: int) -> None:
        if recording_id not in self._deliveries:
            self._deliveries[recording_id] = asyncio.create_task(
                self._deliver_later(recording_id), name=f"meeting-voice-delivery-{recording_id}")

    async def _deliver_later(self, recording_id: int) -> None:
        await asyncio.sleep(DELIVERY_FALLBACK_S)
        self._deliveries.pop(recording_id, None)
        log.warning("Enregistrement %s : fin de transcription jamais annoncée par le moteur, envoi du texte reçu", recording_id)
        await self.deliver_transcript(recording_id)

    async def deliver_transcript(self, recording_id: int) -> int:
        """Envoie la transcription d'un enregistrement terminé en message privé (une seule fois). Renvoie le nombre d'envois."""
        task = self._deliveries.pop(recording_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        claimed = self.service.claim_delivery(recording_id)
        if claimed is None:
            return 0
        transcript, detail, recipients = claimed
        label = f"#{detail.meeting.id} « {detail.meeting.title} »"
        count = len(transcript.segments)
        text = render_transcript(detail, [transcript]) if count else ""
        sent = 0
        for user_id in recipients:
            try:
                user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
                if count:
                    file = discord.File(io.BytesIO(text.encode("utf-8")),
                                        filename=f"transcription-reunion-{detail.meeting.id}-{recording_id}.txt")
                    await user.send(DELIVERY.format(label=discord.utils.escape_markdown(label), count=count),
                                    file=file, allowed_mentions=NO_MENTIONS)
                else:
                    await user.send(DELIVERY_EMPTY.format(label=discord.utils.escape_markdown(label)),
                                    allowed_mentions=NO_MENTIONS)
                sent += 1
            except discord.HTTPException as exc:  # messages privés fermés : le bouton « Transcription » reste
                log.info("Transcription %s non envoyée en message privé à %s (%s)", recording_id, user_id,
                         getattr(exc, "status", type(exc).__name__))
        log.info("Transcription de l'enregistrement %s envoyée en message privé (%d/%d, %d segment(s))",
                 recording_id, sent, len(recipients), count)
        await self.refresh_panel(detail.meeting.id)  # le bouton « Transcription » apparaît
        return sent

    async def refresh_panel(self, meeting_id: int) -> None:
        """Met à jour les boutons du panneau de la réunion (Enregistrer / Arrêter / Transcription)."""
        cog = self.bot.get_cog("MeetingsCog")
        if cog is None:
            return
        try:
            await cog.refresh_panel(self.bot.meetings.get(meeting_id))
        except Exception:
            log.warning("Panneau de la réunion %s non actualisé après l'enregistrement", meeting_id, exc_info=True)

    async def _notify(self, channel: Any, reason: str) -> None:
        if isinstance(channel, discord.VoiceChannel):
            try:
                await channel.send(STOPPED.format(reason=discord.utils.escape_markdown(reason)), allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                log.info("Fin d'enregistrement non annoncée (salon %s)", channel.id)

    async def on_protocol_left(self, reason: str) -> None:
        recording = self.service.active()
        if recording is not None:
            asyncio.create_task(self.finish(recording, "stopped", reason), name="meeting-voice-left")

    async def on_meeting_closed(self, meeting_id: int, status_label: str) -> None:
        recording = self.service.active_for(meeting_id)
        if recording is not None:
            await self.finish(recording, "stopped", f"réunion {status_label}")

    # --- Refus individuels et participants ------------------------------------------------

    async def set_optout(self, recording_id: int, user_id: int, refused: bool) -> None:
        self.service.set_optout(recording_id, user_id, refused)
        await self.bridge.send({"t": "consent", "user_id": str(user_id), "granted": not refused})

    def _optouts(self, recording: Recording, channel: Any) -> list[str]:
        ids = {str(u) for u in self.service.optouts(recording.id)}
        if isinstance(channel, discord.VoiceChannel):
            ids |= {str(m.id) for m in channel.members if m.bot}  # bots jamais écoutés
        return sorted(ids)

    def _members(self, channel: Any) -> list[str]:
        if not isinstance(channel, discord.VoiceChannel):
            return []
        me = self.bot.user.id if self.bot.user else None
        return [str(uid) for uid in channel.voice_states if uid != me]

    async def send_join(self, proto: BridgeVoiceProtocol) -> None:
        recording = self.service.active()
        assert self.bot.user is not None and recording is not None
        await self.bridge.send({
            "t": "join", "recording_id": recording.id, "guild_id": str(proto.guild.id), "channel_id": str(proto.channel.id),
            "bot_user_id": str(self.bot.user.id), "self_mute": proto.self_mute, "self_deaf": proto.self_deaf,
            "optout": self._optouts(recording, proto.channel), "members": self._members(proto.channel),
        })

    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        recording = self.service.active()
        if recording is None or (self.bot.user and member.id == self.bot.user.id):
            return
        ch = recording.voice_channel_id
        was = before.channel is not None and before.channel.id == ch
        now = after.channel is not None and after.channel.id == ch
        if was == now:
            return
        channel = after.channel if now else before.channel
        if now and member.bot:
            await self.bridge.send({"t": "consent", "user_id": str(member.id), "granted": False})
        await self.bridge.send({"t": "members", "guild_id": str(member.guild.id), "members": self._members(channel),
                                "change": {"user_id": str(member.id), "joined": now}})
        if now and not member.bot and isinstance(channel, discord.VoiceChannel):
            try:
                await channel.send(LATE_NOTICE, view=optout_view(recording.id), allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                log.info("Avis d'enregistrement non publié (salon %s)", ch)
        self._check_empty(recording, channel)

    def _check_empty(self, recording: Recording, channel: Any) -> None:
        humans = [m for m in getattr(channel, "members", []) if not m.bot]
        if humans:
            if self._empty_task is not None:
                self._empty_task.cancel()
                self._empty_task = None
        elif self._empty_task is None or self._empty_task.done():
            self._empty_task = asyncio.create_task(self._stop_if_still_empty(recording.id), name="meeting-voice-empty")

    async def _stop_if_still_empty(self, recording_id: int) -> None:
        await asyncio.sleep(EMPTY_GRACE_S)
        recording = self.service.active()
        if recording is None or recording.id != recording_id:
            return
        channel = self.bot.get_channel(recording.voice_channel_id)
        if not [m for m in getattr(channel, "members", []) if not m.bot]:
            await self.finish(recording, "stopped", "salon vocal vide")

    # --- Moteur ---------------------------------------------------------------------------

    async def on_engine_connected(self, hello: dict[str, Any]) -> None:
        if self._lost_task is not None:
            self._lost_task.cancel()
            self._lost_task = None
        recording = self.service.active()
        active = {str(g) for g in hello.get("active_guilds") or []}
        if recording is None:
            for guild_id in active:  # connexion vocale d'avant un redémarrage de Samae : on la ferme
                await self.bridge.send({"t": "leave", "guild_id": guild_id})
            return
        proto = self.protocol(recording.guild_id)
        if proto is None:
            await self.finish(recording, "interrupted", "connexion vocale perdue pendant l'absence du moteur")
            return
        if str(proto.guild.id) in active:
            log.info("Pont vocal rétabli : le moteur a gardé la connexion vocale, refus resynchronisés")
            for uid in self._optouts(recording, proto.channel):
                await self.bridge.send({"t": "consent", "user_id": uid, "granted": False})
            await self.bridge.send({"t": "members", "guild_id": str(proto.guild.id), "members": self._members(proto.channel)})
            return
        log.warning("Le moteur vocal a redémarré sans connexion vocale : reconnexion au salon")
        proto.ready.clear()
        proto.resuming = True
        try:
            await proto.guild.change_voice_state(channel=None)
            await asyncio.sleep(1.5)
            await self.send_join(proto)
            await asyncio.wait_for(proto.ready.wait(), RESUME_TIMEOUT_S)
            log.info("Reprise de l'enregistrement %s : connexion vocale rétablie", recording.id)
        except asyncio.TimeoutError:
            proto.resuming = False
            await self.finish(recording, "failed", "reprise impossible après le redémarrage du moteur vocal")
        finally:
            proto.resuming = False

    async def on_engine_lost(self) -> None:
        if self.service.active() is not None and (self._lost_task is None or self._lost_task.done()):
            self._lost_task = asyncio.create_task(self._fail_if_engine_absent(), name="meeting-voice-lost")

    async def _fail_if_engine_absent(self) -> None:
        await asyncio.sleep(ENGINE_LOST_GRACE_S)
        recording = self.service.active()
        if recording is not None and not self.engine_connected:
            await self.finish(recording, "failed", "moteur vocal injoignable depuis 5 minutes")

    async def on_engine_message(self, msg: dict[str, Any]) -> None:
        t = msg.get("t")
        if t == "gateway":
            await self.forward_gateway(msg.get("d") or {})
        elif t == "ready":
            recording = self.service.active()
            proto = self.protocol(recording.guild_id) if recording else None
            if proto is not None:
                proto.ready.set()
        elif t == "disconnected":
            log.warning("Moteur vocal : connexion vocale interrompue (%s)", str(msg.get("reason"))[:100])
        elif t == "segment":
            await self.on_segment(msg)
        elif t == "recording_done":
            try:
                recording_id = int(msg["recording_id"])
            except (KeyError, TypeError, ValueError):
                return
            await self.bridge.send({"t": "done_ack", "recording_id": recording_id})
            recording = self.service.get(recording_id)
            if recording is not None and not recording.active:
                # Tâche à part : l'envoi des messages privés ne doit pas bloquer la lecture du pont.
                asyncio.create_task(self.deliver_transcript(recording_id), name="meeting-voice-deliver")
        elif t == "metrics":
            if self._metrics is not None and not self._metrics.done():
                self._metrics.set_result(msg)
        elif t == "log":
            log.info("Moteur vocal : %s", str(msg.get("text"))[:300])

    async def on_segment(self, msg: dict[str, Any]) -> None:
        try:
            recording_id = int(msg["recording_id"])
            user_id = int(msg["user_id"])
        except (KeyError, TypeError, ValueError):
            self.segments["invalid"] += 1
            return
        recording = self.service.get(recording_id)
        if recording is None:
            self.segments["invalid"] += 1
            return
        if not self.service.add_segment(recording_id, msg, self._speaker_name(recording, user_id)):
            self.segments["invalid"] += 1
            log.warning("Segment invalide refusé (enregistrement %s)", recording_id)
            return
        self.segments["saved"] += 1
        await self.bridge.send({"t": "segment_ack", "recording_id": recording_id, "seq": msg.get("seq")})

    def _speaker_name(self, recording: Recording, user_id: int) -> str:
        guild = self.bot.get_guild(recording.guild_id) if recording.guild_id else None
        member = guild.get_member(user_id) if guild else None
        return member.display_name if member else f"membre …{str(user_id)[-4:]}"

    async def forward_gateway(self, payload: dict[str, Any]) -> None:
        """Le moteur demande un changement d'état vocal (op 4) : seulement le salon de l'enregistrement en cours, ou le départ."""
        d = payload.get("d") or {}
        recording = self.service.active()
        guild = self.bot.get_guild(recording.guild_id) if recording and recording.guild_id else None
        channel_id = d.get("channel_id")
        if channel_id is None and recording is None and payload.get("op") == 4:
            # Départ demandé par le moteur après un arrêt : Samae a déjà quitté le salon, rien à faire.
            log.debug("Moteur vocal : départ du salon déjà effectué")
            return
        allowed = (payload.get("op") == 4 and guild is not None and str(d.get("guild_id")) == str(guild.id)
                   and (channel_id is None or str(channel_id) == str(recording.voice_channel_id)))  # type: ignore[union-attr]
        if not allowed:
            self.gateway_ops["refused"] += 1
            log.warning("Moteur vocal : op %s refusé (serveur ou salon non autorisé)", payload.get("op"))
            return
        self.gateway_ops["accepted"] += 1
        await guild.change_voice_state(  # type: ignore[union-attr]
            channel=discord.Object(int(channel_id)) if channel_id else None,
            self_mute=bool(d.get("self_mute")), self_deaf=bool(d.get("self_deaf")),
        )

    async def request_metrics(self) -> dict[str, Any] | None:
        self._metrics = asyncio.get_running_loop().create_future()
        if not await self.bridge.send({"t": "metrics_request"}):
            return None
        try:
            return await asyncio.wait_for(self._metrics, 5)
        except asyncio.TimeoutError:
            return None

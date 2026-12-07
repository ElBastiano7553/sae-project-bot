"""Enregistrement vocal et transcription des réunions (1.18.0) : règles métier, sans discord.py.

Modèle d'accord retenu par l'équipe (7/12/2026) : le lancement par un administrateur du bot vaut
accord pour la réunion. Garde-fous conservés : annonce dans le chat du salon vocal, avis à chaque
arrivée, bouton individuel « Ne pas m'enregistrer » (réversible), bots jamais écoutés, aucun audio
conservé (seul le texte transcrit sur le PC est reçu).

Qui peut faire quoi :
* lancer : administrateur du bot, réunion prévue ou en cours, un seul enregistrement à la fois ;
* arrêter : responsable de la réunion ou administrateur ;
* lire la transcription : responsable de la réunion ou administrateur ;
* supprimer la transcription : administrateur, après confirmation, enregistrement terminé.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from src.database.meeting_recordings import MeetingRecordingRepository, Recording, Segment
from src.database.meetings import MeetingDetail
from src.services.meetings import OPEN_STATUSES, STATUS_LABELS, Actor, MeetingError, MeetingService, PermissionDenied

log = logging.getLogger(__name__)

SEGMENT_TEXT_MAX = 4000  # un segment de parole fait au plus ~30 s : au-delà, le message du moteur est refusé
SPEAKER_NAME_MAX = 100


@dataclass(frozen=True)
class Transcript:
    recording: Recording
    segments: list[Segment]


class MeetingRecordingService:
    def __init__(self, repo: MeetingRecordingRepository, meetings: MeetingService) -> None:
        self.repo = repo
        self.meetings = meetings

    # --- Lancement et arrêt ----------------------------------------------------------

    def begin(self, detail: MeetingDetail, actor: Actor, voice_channel_id: int) -> Recording:
        """Réserve l'enregistrement (état « starting ») ; la couche vocale se connecte ensuite."""
        if not actor.is_admin:
            raise PermissionDenied("Seul un administrateur du bot peut lancer l'enregistrement d'une réunion.")
        status = detail.meeting.status
        if status not in OPEN_STATUSES:
            raise MeetingError(
                f"Impossible d'enregistrer la réunion #{detail.meeting.id} : elle est {STATUS_LABELS[status]}."
            )
        recording_id = self.repo.start(
            meeting_id=detail.meeting.id, guild_id=actor.guild_id, voice_channel_id=voice_channel_id, actor=actor.ref
        )
        if recording_id is None:
            active = self.repo.active()
            where = f" (réunion #{active.meeting_id})" if active else ""
            raise MeetingError(f"Un enregistrement est déjà en cours{where} : un seul à la fois.")
        recording = self.repo.get(recording_id)
        assert recording is not None
        return recording

    def confirm_started(self, recording_id: int) -> bool:
        return self.repo.mark_recording(recording_id)

    def stop(self, recording: Recording, actor: Actor, reason: str = "arrêté depuis Discord") -> Recording:
        """Arrêt demandé par une personne : responsable de la réunion ou administrateur."""
        detail = self.meetings.get(recording.meeting_id, actor.guild_id)
        if not MeetingService.can_control(detail, actor):
            raise PermissionDenied("Seul le responsable de la réunion ou un administrateur du bot peut arrêter l'enregistrement.")
        done = self.repo.finish(recording.id, "stopped", reason, actor.ref)
        if done is None:
            raise MeetingError("Cet enregistrement est déjà terminé.")
        return done

    def end(self, recording_id: int, status: str, reason: str) -> Recording | None:
        """Fin décidée par Samae (salon vide, réunion close, échec de connexion, moteur perdu)."""
        return self.repo.finish(recording_id, status, reason, (0, "Samae"))

    def interrupt_leftovers(self) -> list[Recording]:
        """Au démarrage : un enregistrement resté actif (Samae arrêté pendant la réunion) est marqué interrompu."""
        return self.repo.interrupt_all_active("Samae a redémarré pendant l'enregistrement")

    # --- Lecture ---------------------------------------------------------------------

    def active(self) -> Recording | None:
        return self.repo.active()

    def get(self, recording_id: int) -> Recording | None:
        return self.repo.get(recording_id)

    def active_for(self, meeting_id: int) -> Recording | None:
        active = self.repo.active()
        return active if active is not None and active.meeting_id == meeting_id else None

    def transcripts(self, detail: MeetingDetail, actor: Actor) -> list[Transcript]:
        if not MeetingService.can_control(detail, actor):
            raise PermissionDenied(
                "La transcription d'une réunion n'est visible que par son responsable et les administrateurs du bot."
            )
        return [Transcript(rec, self.repo.segments(rec.id)) for rec in self.repo.for_meeting(detail.meeting.id)]

    # --- Pendant l'enregistrement ------------------------------------------------------

    def set_optout(self, recording_id: int, user_id: int, refused: bool) -> Recording:
        """Bouton « Ne pas m'enregistrer » / « Annuler mon refus ». Refusé si l'enregistrement est terminé."""
        recording = self.repo.get(recording_id)
        if recording is None or not recording.active:
            raise MeetingError("Cet enregistrement est terminé : rien n'est plus écouté.")
        self.repo.set_optout(recording_id, user_id, refused)
        return recording

    def optouts(self, recording_id: int) -> set[int]:
        return self.repo.optouts(recording_id)

    def add_segment(self, recording_id: int, message: dict, speaker_name: str) -> bool:
        """Segment de texte reçu du moteur vocal. Renvoie ``True`` s'il est (ou était déjà) traité.

        ``False`` : message invalide, à ne pas acquitter (le moteur le garde et le journalise).
        Un segment d'une personne qui a refusé, ou d'une transcription supprimée, est acquitté sans être gardé.
        """
        try:
            seq = int(message["seq"])
            user_id = int(message["user_id"])
            duration_ms = max(0, int(message.get("duration_ms") or 0))
            text = str(message["text"]).strip()
            started_at = _iso(str(message["started_at"]))
        except (KeyError, TypeError, ValueError):
            return False
        if seq < 0 or len(text) > SEGMENT_TEXT_MAX:
            return False
        language = str(message.get("lang") or "")[:8] or None
        if text:
            self.repo.add_segment(
                recording_id=recording_id, seq=seq, user_id=user_id, speaker_name=speaker_name[:SPEAKER_NAME_MAX],
                started_at=started_at, duration_ms=duration_ms, language=language, text=text,
            )
        return True

    # --- Envoi en message privé (1.19.0) ------------------------------------------------

    def claim_delivery(self, recording_id: int) -> tuple[Transcript, MeetingDetail, list[int]] | None:
        """Transcription d'un enregistrement terminé à envoyer en message privé, une seule fois.

        Destinataires : la personne qui a lancé l'enregistrement et le responsable de la réunion (sans doublon).
        ``None`` : déjà envoyée, supprimée, encore en cours ou introuvable.
        """
        recording = self.repo.get(recording_id)
        if recording is None or recording.active or not self.repo.claim_delivery(recording_id):
            return None
        detail = self.meetings.get(recording.meeting_id)
        recipients = list(dict.fromkeys([recording.started_by, detail.meeting.leader_id]))
        return Transcript(recording, self.repo.segments(recording_id)), detail, recipients

    # --- Suppression -----------------------------------------------------------------

    def ensure_can_delete(self, detail: MeetingDetail, actor: Actor) -> list[Recording]:
        """Vérification avant la confirmation : enregistrements terminés dont le texte peut être supprimé."""
        if not actor.is_admin:
            raise PermissionDenied("Seul un administrateur du bot peut supprimer une transcription.")
        recordings = [r for r in self.repo.for_meeting(detail.meeting.id)
                      if not r.active and r.transcript_deleted_at is None]
        if not recordings:
            if self.active_for(detail.meeting.id):
                raise MeetingError("Arrêtez d'abord l'enregistrement en cours.")
            raise MeetingError(f"La réunion #{detail.meeting.id} n'a aucune transcription à supprimer.")
        return recordings

    def delete_transcripts(self, detail: MeetingDetail, actor: Actor) -> int:
        """Supprime le texte de tous les enregistrements terminés de la réunion. Renvoie le nombre de segments supprimés."""
        recordings = self.ensure_can_delete(detail, actor)
        removed = 0
        for recording in recordings:
            removed += self.repo.delete_transcript(recording.id, actor.ref) or 0
        return removed


def _iso(raw: str) -> str:
    """Horodatage ISO 8601 du moteur, ramené en UTC « AAAA-MM-JJ HH:MM:SS.mmm »."""
    value = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def render_transcript(detail: MeetingDetail, transcripts: list[Transcript]) -> str:
    """Texte brut de la transcription (pièce jointe .txt), dans l'ordre de la parole."""
    lines = [f"Transcription de la réunion #{detail.meeting.id} : {detail.meeting.title}",
             "Texte transcrit localement (faster-whisper) ; aucun audio n'a été conservé.", ""]
    for transcript in transcripts:
        rec = transcript.recording
        lines.append(f"=== Enregistrement {rec.id} : lancé par {rec.started_by_name} le {rec.started_at} UTC"
                     f"{f', fin {rec.ended_at} UTC' if rec.ended_at else ''} ===")
        if rec.transcript_deleted_at:
            lines.append(f"(transcription supprimée le {rec.transcript_deleted_at} UTC)")
        elif not transcript.segments:
            lines.append("(aucune parole transcrite)")
        for seg in transcript.segments:
            lines.append(f"[{seg.started_at[11:19]}] {seg.speaker_name} : {seg.text}")
        lines.append("")
    return "\n".join(lines)

"""Dépôt des enregistrements vocaux de réunion (1.18.0) : seul endroit où l'on écrit leur SQL.

Aucun audio n'est jamais stocké : seulement l'état de l'enregistrement, les refus individuels
(« Ne pas m'enregistrer ») et le texte transcrit sur le PC. Les écritures concurrentes sont
vérifiées dans la transaction (``INSERT … SELECT … WHERE``, ``UPDATE … WHERE état attendu``),
et chaque action importante est inscrite dans ``meeting_log`` de la réunion.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from src.database.connection import Database

ACTIVE_STATUSES = ("starting", "recording")


@dataclass(frozen=True)
class Recording:
    id: int
    meeting_id: int
    guild_id: int | None
    voice_channel_id: int
    started_by: int
    started_by_name: str
    status: str  # starting, recording, stopped, failed, interrupted
    stop_reason: str | None
    started_at: str
    ended_at: str | None
    transcript_deleted_at: str | None
    transcript_deleted_by: int | None
    transcript_sent_at: str | None = None  # envoi de la transcription en message privé (v18)

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES


@dataclass(frozen=True)
class Segment:
    recording_id: int
    seq: int
    user_id: int
    speaker_name: str
    started_at: str
    duration_ms: int
    language: str | None
    text: str


_COLUMNS = (
    "id, meeting_id, guild_id, voice_channel_id, started_by, started_by_name, status, stop_reason, started_at, "
    "ended_at, transcript_deleted_at, transcript_deleted_by, transcript_sent_at"
)
_ACTIVE_SQL = "('starting', 'recording')"


def _recording(row: sqlite3.Row) -> Recording:
    return Recording(**{key: row[key] for key in row.keys()})


class MeetingRecordingRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    # --- Écritures ---------------------------------------------------------------

    def start(self, *, meeting_id: int, guild_id: int | None, voice_channel_id: int, actor: tuple[int, str]) -> int | None:
        """Crée l'enregistrement (état « starting ») si aucun autre n'est en cours, partout.

        Renvoie ``None`` si un enregistrement est déjà en cours (un seul moteur vocal, une seule voix à la fois).
        """
        with self._conn:
            cursor = self._conn.execute(
                f"""
                INSERT INTO meeting_recordings (meeting_id, guild_id, voice_channel_id, started_by, started_by_name)
                SELECT ?, ?, ?, ?, ?
                 WHERE NOT EXISTS (SELECT 1 FROM meeting_recordings WHERE status IN {_ACTIVE_SQL})
                """,
                (meeting_id, guild_id, voice_channel_id, actor[0], actor[1]),
            )
            if cursor.rowcount != 1:
                return None
            recording_id = int(cursor.lastrowid)
            self._log(meeting_id, actor, "enregistrement lancé", f"enregistrement {recording_id}, salon vocal {voice_channel_id}")
        return recording_id

    def mark_recording(self, recording_id: int) -> bool:
        """« starting » → « recording » (le moteur a confirmé la connexion vocale)."""
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE meeting_recordings SET status = 'recording' WHERE id = ? AND status = 'starting'", (recording_id,)
            )
        return cursor.rowcount == 1

    def finish(self, recording_id: int, status: str, reason: str, actor: tuple[int, str]) -> Recording | None:
        """Termine un enregistrement encore actif (stopped, failed ou interrupted). ``None`` s'il ne l'était plus."""
        if status not in ("stopped", "failed", "interrupted"):
            raise ValueError(f"état de fin inconnu : {status}")
        with self._conn:
            cursor = self._conn.execute(
                f"""
                UPDATE meeting_recordings SET status = ?, stop_reason = ?, ended_at = datetime('now')
                 WHERE id = ? AND status IN {_ACTIVE_SQL}
                """,
                (status, reason, recording_id),
            )
            if cursor.rowcount != 1:
                return None
            recording = self.get(recording_id)
            assert recording is not None
            label = {"stopped": "enregistrement arrêté", "failed": "enregistrement en échec",
                     "interrupted": "enregistrement interrompu"}[status]
            self._log(recording.meeting_id, actor, label, f"enregistrement {recording_id} : {reason}")
        return recording

    def interrupt_all_active(self, reason: str) -> list[Recording]:
        """Au démarrage de Samae : un enregistrement resté actif ne peut plus l'être (le moteur a été lâché)."""
        ids = [int(r["id"]) for r in self._conn.execute(f"SELECT id FROM meeting_recordings WHERE status IN {_ACTIVE_SQL}")]
        done = []
        for recording_id in ids:
            recording = self.finish(recording_id, "interrupted", reason, (0, "Samae"))
            if recording is not None:
                done.append(recording)
        return done

    def add_segment(
        self,
        *,
        recording_id: int,
        seq: int,
        user_id: int,
        speaker_name: str,
        started_at: str,
        duration_ms: int,
        language: str | None,
        text: str,
    ) -> bool:
        """Ajoute un segment de texte. Idempotent : un renvoi (même ``seq``) est ignoré.

        Refusé si l'enregistrement n'existe pas, si sa transcription a été supprimée ou si la personne
        a refusé d'être enregistrée (un segment en vol au moment du clic ne doit pas être gardé).
        Renvoie ``True`` seulement si le segment a été écrit.
        """
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO meeting_transcript_segments
                       (recording_id, seq, user_id, speaker_name, started_at, duration_ms, language, text)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?
                 WHERE EXISTS (SELECT 1 FROM meeting_recordings WHERE id = ? AND transcript_deleted_at IS NULL)
                   AND NOT EXISTS (SELECT 1 FROM meeting_recording_optouts WHERE recording_id = ? AND user_id = ?)
                """,
                (recording_id, seq, user_id, speaker_name, started_at, duration_ms, language, text,
                 recording_id, recording_id, user_id),
            )
        return cursor.rowcount == 1

    def set_optout(self, recording_id: int, user_id: int, refused: bool) -> bool:
        """Enregistre (ou annule) le refus d'une personne. Renvoie ``True`` si l'état a changé."""
        with self._conn:
            if refused:
                cursor = self._conn.execute(
                    "INSERT OR IGNORE INTO meeting_recording_optouts (recording_id, user_id) VALUES (?, ?)",
                    (recording_id, user_id),
                )
            else:
                cursor = self._conn.execute(
                    "DELETE FROM meeting_recording_optouts WHERE recording_id = ? AND user_id = ?", (recording_id, user_id)
                )
        return cursor.rowcount == 1

    def delete_transcript(self, recording_id: int, actor: tuple[int, str]) -> int | None:
        """Supprime le texte transcrit d'un enregistrement terminé (demande explicite d'un administrateur).

        L'enregistrement lui-même reste (qui l'a lancé, quand, et qui a supprimé le texte), pour la traçabilité.
        Renvoie le nombre de segments supprimés, ou ``None`` si l'enregistrement est introuvable, encore actif
        ou déjà vidé.
        """
        with self._conn:
            cursor = self._conn.execute(
                f"""
                UPDATE meeting_recordings SET transcript_deleted_at = datetime('now'), transcript_deleted_by = ?
                 WHERE id = ? AND transcript_deleted_at IS NULL AND status NOT IN {_ACTIVE_SQL}
                """,
                (actor[0], recording_id),
            )
            if cursor.rowcount != 1:
                return None
            removed = self._conn.execute(
                "DELETE FROM meeting_transcript_segments WHERE recording_id = ?", (recording_id,)
            ).rowcount
            meeting_id = self._conn.execute(
                "SELECT meeting_id FROM meeting_recordings WHERE id = ?", (recording_id,)
            ).fetchone()["meeting_id"]
            self._log(meeting_id, actor, "transcription supprimée", f"enregistrement {recording_id}, {removed} segment(s)")
        return removed

    def claim_delivery(self, recording_id: int) -> bool:
        """Réserve l'envoi de la transcription en message privé : vrai une seule fois, enregistrement terminé."""
        with self._conn:
            cursor = self._conn.execute(
                f"""
                UPDATE meeting_recordings SET transcript_sent_at = datetime('now')
                 WHERE id = ? AND transcript_sent_at IS NULL AND transcript_deleted_at IS NULL
                   AND status NOT IN {_ACTIVE_SQL}
                """,
                (recording_id,),
            )
        return cursor.rowcount == 1

    def _log(self, meeting_id: int, actor: tuple[int, str], action: str, detail: str) -> None:
        self._conn.execute(
            "INSERT INTO meeting_log (meeting_id, user_id, user_name, action, detail) VALUES (?, ?, ?, ?, ?)",
            (meeting_id, actor[0], actor[1], action, detail),
        )

    # --- Lectures ----------------------------------------------------------------

    def get(self, recording_id: int) -> Recording | None:
        row = self._conn.execute(f"SELECT {_COLUMNS} FROM meeting_recordings WHERE id = ?", (recording_id,)).fetchone()
        return _recording(row) if row else None

    def active(self) -> Recording | None:
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM meeting_recordings WHERE status IN {_ACTIVE_SQL} ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return _recording(row) if row else None

    def for_meeting(self, meeting_id: int) -> list[Recording]:
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM meeting_recordings WHERE meeting_id = ? ORDER BY id", (meeting_id,)
        ).fetchall()
        return [_recording(r) for r in rows]

    def segments(self, recording_id: int) -> list[Segment]:
        rows = self._conn.execute(
            """
            SELECT recording_id, seq, user_id, speaker_name, started_at, duration_ms, language, text
              FROM meeting_transcript_segments WHERE recording_id = ? ORDER BY started_at, seq
            """,
            (recording_id,),
        ).fetchall()
        return [Segment(**{key: r[key] for key in r.keys()}) for r in rows]

    def segment_count(self, recording_id: int) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM meeting_transcript_segments WHERE recording_id = ?", (recording_id,)
        ).fetchone()
        return int(row["n"])

    def optouts(self, recording_id: int) -> set[int]:
        rows = self._conn.execute(
            "SELECT user_id FROM meeting_recording_optouts WHERE recording_id = ?", (recording_id,)
        ).fetchall()
        return {int(r["user_id"]) for r in rows}

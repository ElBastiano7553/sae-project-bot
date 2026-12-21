"""Dépôts de l'IA locale (1.20.0) : file de tâches, comptes rendus d'IA, conversations /ia discuter.

Seul endroit où l'on écrit leur SQL. Les changements d'état concurrents sont vérifiés dans la
transaction (``UPDATE … WHERE état attendu``, index unique partiel sur les tâches non terminées).
Aucun texte de transcription n'est copié dans ``ai_jobs`` : une tâche désigne la réunion, le
contenu est relu au moment du traitement (une transcription supprimée entre-temps n'est pas traitée).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from src.database.connection import Database

PENDING, RUNNING, COMPLETED, FAILED = "pending", "running", "completed", "failed"
ERROR_MAX = 300  # message d'erreur technique, jamais de contenu


@dataclass(frozen=True)
class AIJob:
    id: int
    kind: str
    dedup_key: str
    meeting_id: int | None
    payload: str
    status: str
    priority: int
    attempts: int
    max_attempts: int
    progress: str | None
    result_ref: str | None
    error: str | None
    created_at: str
    updated_at: str
    not_before: str
    started_at: str | None
    finished_at: str | None

    @property
    def data(self) -> dict:
        try:
            value = json.loads(self.payload or "{}")
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}


_JOB_COLUMNS = (
    "id, kind, dedup_key, meeting_id, payload, status, priority, attempts, max_attempts, progress, result_ref, error, "
    "created_at, updated_at, not_before, started_at, finished_at"
)


def _job(row: sqlite3.Row) -> AIJob:
    return AIJob(**{k: row[k] for k in row.keys()})


class AIJobRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    def enqueue(
        self, kind: str, dedup_key: str, *, meeting_id: int | None = None, payload: dict | None = None,
        priority: int = 10, max_attempts: int = 3, once: bool = False,
    ) -> int | None:
        """Ajoute une tâche. ``None`` si une tâche de même clé est déjà en attente ou en cours
        (ou, avec ``once``, a déjà existé quel que soit son état : pas de relance automatique)."""
        statuses = "('pending', 'running', 'completed', 'failed')" if once else "('pending', 'running')"
        try:
            with self._conn:
                cursor = self._conn.execute(
                    f"""
                    INSERT INTO ai_jobs (kind, dedup_key, meeting_id, payload, priority, max_attempts)
                    SELECT ?, ?, ?, ?, ?, ?
                     WHERE NOT EXISTS (SELECT 1 FROM ai_jobs WHERE dedup_key = ? AND status IN {statuses})
                    """,
                    (kind, dedup_key, meeting_id, json.dumps(payload or {}, ensure_ascii=False), int(priority),
                     int(max_attempts), dedup_key),
                )
        except sqlite3.IntegrityError:  # course perdue contre une autre insertion : l'index unique partiel tranche
            return None
        return int(cursor.lastrowid) if cursor.rowcount == 1 else None

    def claim_next(self) -> AIJob | None:
        """Prend la prochaine tâche prête, seulement si aucune n'est en cours (un seul calcul à la fois)."""
        with self._conn:
            row = self._conn.execute(
                """
                SELECT id FROM ai_jobs
                 WHERE status = 'pending' AND not_before <= datetime('now')
                 ORDER BY priority, id LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            cursor = self._conn.execute(
                """
                UPDATE ai_jobs SET status = 'running', attempts = attempts + 1, started_at = datetime('now'),
                       updated_at = datetime('now'), progress = NULL, error = NULL
                 WHERE id = ? AND status = 'pending'
                   AND NOT EXISTS (SELECT 1 FROM ai_jobs WHERE status = 'running')
                """,
                (row["id"],),
            )
            if cursor.rowcount != 1:
                return None
        return self.get(int(row["id"]))

    def set_progress(self, job_id: int, progress: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE ai_jobs SET progress = ?, updated_at = datetime('now') WHERE id = ? AND status = 'running'",
                (progress[:200], job_id),
            )

    def complete(self, job_id: int, result_ref: str | None = None) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE ai_jobs SET status = 'completed', result_ref = ?, finished_at = datetime('now'),
                       updated_at = datetime('now'), error = NULL
                 WHERE id = ? AND status = 'running'
                """,
                (result_ref, job_id),
            )
        return cursor.rowcount == 1

    def fail(self, job_id: int, error: str, *, retry_in_seconds: int | None = None) -> str | None:
        """Échec d'un essai. Remis en attente (après ``retry_in_seconds``) s'il reste des essais, sinon « failed ».

        ``retry_in_seconds=None`` : échec définitif (erreur non temporaire). Renvoie le nouvel état.
        """
        job = self.get(job_id)
        if job is None or job.status != RUNNING:
            return None
        retry = retry_in_seconds is not None and job.attempts < job.max_attempts
        with self._conn:
            if retry:
                self._conn.execute(
                    """
                    UPDATE ai_jobs SET status = 'pending', error = ?, updated_at = datetime('now'),
                           not_before = datetime('now', ?)
                     WHERE id = ? AND status = 'running'
                    """,
                    (error[:ERROR_MAX], f"+{int(retry_in_seconds)} seconds", job_id),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE ai_jobs SET status = 'failed', error = ?, finished_at = datetime('now'), updated_at = datetime('now')
                     WHERE id = ? AND status = 'running'
                    """,
                    (error[:ERROR_MAX], job_id),
                )
        return PENDING if retry else FAILED

    def postpone(self, job_id: int, seconds: int, reason: str) -> bool:
        """Remet une tâche en cours en attente sans compter d'essai (ex. : enregistrement vocal en cours)."""
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE ai_jobs SET status = 'pending', attempts = MAX(attempts - 1, 0), progress = ?,
                       not_before = datetime('now', ?), updated_at = datetime('now')
                 WHERE id = ? AND status = 'running'
                """,
                (reason[:200], f"+{int(seconds)} seconds", job_id),
            )
        return cursor.rowcount == 1

    def recover_interrupted(self) -> list[AIJob]:
        """Au démarrage : une tâche restée « running » (Samae arrêté pendant le calcul) est remise en attente,
        ou marquée en échec si elle a épuisé ses essais (évite une tâche qui ferait planter Samae en boucle)."""
        rows = self._conn.execute("SELECT id FROM ai_jobs WHERE status = 'running'").fetchall()
        with self._conn:
            self._conn.execute(
                """
                UPDATE ai_jobs SET status = 'failed', error = 'interrompue (redémarrage) après le dernier essai',
                       finished_at = datetime('now'), updated_at = datetime('now')
                 WHERE status = 'running' AND attempts >= max_attempts
                """
            )
            self._conn.execute(
                """
                UPDATE ai_jobs SET status = 'pending', progress = 'reprise après redémarrage', updated_at = datetime('now')
                 WHERE status = 'running'
                """
            )
        return [job for r in rows if (job := self.get(int(r["id"]))) is not None]

    def get(self, job_id: int) -> AIJob | None:
        row = self._conn.execute(f"SELECT {_JOB_COLUMNS} FROM ai_jobs WHERE id = ?", (job_id,)).fetchone()
        return _job(row) if row else None

    def for_key(self, dedup_key: str) -> list[AIJob]:
        rows = self._conn.execute(f"SELECT {_JOB_COLUMNS} FROM ai_jobs WHERE dedup_key = ? ORDER BY id", (dedup_key,))
        return [_job(r) for r in rows]

    def by_status(self, status: str, limit: int = 50) -> list[AIJob]:
        rows = self._conn.execute(
            f"SELECT {_JOB_COLUMNS} FROM ai_jobs WHERE status = ? ORDER BY priority, id LIMIT ?", (status, limit)
        )
        return [_job(r) for r in rows]

    def counts(self) -> dict[str, int]:
        rows = self._conn.execute("SELECT status, COUNT(*) AS n FROM ai_jobs GROUP BY status").fetchall()
        return {r["status"]: int(r["n"]) for r in rows}


# --- Comptes rendus d'IA ---------------------------------------------------------------------

DRAFT, VALIDATED, REJECTED, PUBLISHED = "draft", "validated", "rejected", "published"


@dataclass(frozen=True)
class AIMinutes:
    id: int
    meeting_id: int
    job_id: int | None
    status: str
    model: str | None
    content_json: str
    draft_markdown: str
    final_markdown: str | None
    stats_json: str
    created_at: str
    reviewed_by: int | None
    reviewed_by_name: str | None
    reviewed_at: str | None
    review_note: str | None
    corrected: int
    dm_sent_at: str | None
    published_at: str | None
    published_channel_id: int | None
    published_message_ids: str | None

    @property
    def text(self) -> str:
        """Texte à publier : la version corrigée par le responsable si elle existe, sinon le brouillon."""
        return self.final_markdown or self.draft_markdown

    @property
    def stats(self) -> dict:
        try:
            return json.loads(self.stats_json or "{}")
        except ValueError:
            return {}


_MINUTES_COLUMNS = (
    "id, meeting_id, job_id, status, model, content_json, draft_markdown, final_markdown, stats_json, created_at, "
    "reviewed_by, reviewed_by_name, reviewed_at, review_note, corrected, dm_sent_at, published_at, "
    "published_channel_id, published_message_ids"
)


def _minutes(row: sqlite3.Row) -> AIMinutes:
    return AIMinutes(**{k: row[k] for k in row.keys()})


class AIMinutesRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    def create(self, *, meeting_id: int, job_id: int | None, model: str | None, content_json: str, draft_markdown: str,
               stats_json: str = "{}") -> int:
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO ai_meeting_minutes (meeting_id, job_id, model, content_json, draft_markdown, stats_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (meeting_id, job_id, model, content_json, draft_markdown, stats_json),
            )
            self._log(meeting_id, (0, "Samae"), "compte rendu IA (brouillon)", f"brouillon {cursor.lastrowid}")
        return int(cursor.lastrowid)

    def review(self, minutes_id: int, to_status: str, actor: tuple[int, str], *, note: str | None = None,
               final_markdown: str | None = None) -> bool:
        """Brouillon → validé ou rejeté (avec, en option, la version corrigée). Une seule fois."""
        if to_status not in (VALIDATED, REJECTED):
            raise ValueError(to_status)
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE ai_meeting_minutes SET status = ?, reviewed_by = ?, reviewed_by_name = ?, reviewed_at = datetime('now'),
                       review_note = ?, final_markdown = COALESCE(?, final_markdown), corrected = corrected + (? IS NOT NULL)
                 WHERE id = ? AND status = 'draft'
                """,
                (to_status, actor[0], actor[1], note, final_markdown, final_markdown, minutes_id),
            )
            if cursor.rowcount == 1:
                m = self.get(minutes_id)
                label = {"validated": "compte rendu IA validé", "rejected": "compte rendu IA rejeté"}[to_status]
                self._log(m.meeting_id, actor, label, f"brouillon {minutes_id}" + (" (corrigé)" if final_markdown else ""))
        return cursor.rowcount == 1

    def correct(self, minutes_id: int, actor: tuple[int, str], final_markdown: str) -> bool:
        """Correction du texte d'un brouillon (reste un brouillon jusqu'à la validation)."""
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE ai_meeting_minutes SET final_markdown = ?, corrected = corrected + 1 WHERE id = ? AND status = 'draft'",
                (final_markdown, minutes_id),
            )
            if cursor.rowcount == 1:
                m = self.get(minutes_id)
                self._log(m.meeting_id, actor, "compte rendu IA corrigé", f"brouillon {minutes_id}")
        return cursor.rowcount == 1

    def claim_dm(self, minutes_id: int) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE ai_meeting_minutes SET dm_sent_at = datetime('now') WHERE id = ? AND dm_sent_at IS NULL", (minutes_id,)
            )
        return cursor.rowcount == 1

    def mark_published(self, minutes_id: int, channel_id: int, message_ids: list[int]) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE ai_meeting_minutes SET status = 'published', published_at = datetime('now'),
                       published_channel_id = ?, published_message_ids = ?
                 WHERE id = ? AND status = 'validated'
                """,
                (channel_id, json.dumps(message_ids), minutes_id),
            )
        return cursor.rowcount == 1

    def get(self, minutes_id: int) -> AIMinutes | None:
        row = self._conn.execute(f"SELECT {_MINUTES_COLUMNS} FROM ai_meeting_minutes WHERE id = ?", (minutes_id,)).fetchone()
        return _minutes(row) if row else None

    def for_meeting(self, meeting_id: int) -> list[AIMinutes]:
        rows = self._conn.execute(
            f"SELECT {_MINUTES_COLUMNS} FROM ai_meeting_minutes WHERE meeting_id = ? ORDER BY id", (meeting_id,)
        )
        return [_minutes(r) for r in rows]

    def undelivered_drafts(self) -> list[AIMinutes]:
        rows = self._conn.execute(
            f"SELECT {_MINUTES_COLUMNS} FROM ai_meeting_minutes WHERE status = 'draft' AND dm_sent_at IS NULL ORDER BY id"
        )
        return [_minutes(r) for r in rows]

    def approved(self, guild_id: int | None, limit: int = 30) -> list[AIMinutes]:
        """Comptes rendus validés ou publiés (seuls consultables par /ia action:reunion), du plus récent au plus ancien."""
        rows = self._conn.execute(
            f"""
            SELECT {', '.join('a.' + c.strip() for c in _MINUTES_COLUMNS.split(','))}
              FROM ai_meeting_minutes a JOIN meetings m ON m.id = a.meeting_id
             WHERE a.status IN ('validated', 'published') AND (? IS NULL OR m.guild_id = ?)
             ORDER BY a.id DESC LIMIT ?
            """,
            (guild_id, guild_id, limit),
        )
        return [_minutes(r) for r in rows]

    def meetings_awaiting(self, key_prefix: str, limit: int = 10) -> list[int]:
        """Réunions terminées, enregistrées, sans aucune tâche de compte rendu (clé ``key_prefix`` + id)."""
        rows = self._conn.execute(
            """
            SELECT DISTINCT m.id FROM meetings m JOIN meeting_recordings r ON r.meeting_id = m.id
             WHERE m.status = 'finished'
               AND NOT EXISTS (SELECT 1 FROM ai_jobs j WHERE j.dedup_key = ? || m.id)
             ORDER BY m.id LIMIT ?
            """,
            (key_prefix, int(limit)),
        ).fetchall()
        return [int(r["id"]) for r in rows]

    def _log(self, meeting_id: int, actor: tuple[int, str], action: str, detail: str) -> None:
        self._conn.execute(
            "INSERT INTO meeting_log (meeting_id, user_id, user_name, action, detail) VALUES (?, ?, ?, ?, ?)",
            (meeting_id, actor[0], actor[1], action, detail),
        )


# --- Conversations /ia discuter ----------------------------------------------------------------


@dataclass(frozen=True)
class Conversation:
    id: int
    thread_id: int
    guild_id: int | None
    user_id: int
    created_at: str
    last_activity_at: str


class AIConversationRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    def open(self, thread_id: int, guild_id: int | None, user_id: int) -> Conversation:
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO ai_conversations (thread_id, guild_id, user_id) VALUES (?, ?, ?)",
                (thread_id, guild_id, user_id),
            )
        conv = self.by_thread(thread_id, active_days=None)
        assert conv is not None
        return conv

    def by_thread(self, thread_id: int, *, active_days: int | None) -> Conversation | None:
        """Conversation du fil ; avec ``active_days``, ``None`` si elle est inactive depuis plus longtemps (expirée)."""
        sql = "SELECT id, thread_id, guild_id, user_id, created_at, last_activity_at FROM ai_conversations WHERE thread_id = ?"
        params: list = [thread_id]
        if active_days is not None:
            sql += " AND last_activity_at >= datetime('now', ?)"
            params.append(f"-{int(active_days)} days")
        row = self._conn.execute(sql, params).fetchone()
        return Conversation(**{k: row[k] for k in row.keys()}) if row else None

    def add(self, conversation_id: int, role: str, content: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO ai_conversation_messages (conversation_id, role, content) VALUES (?, ?, ?)",
                (conversation_id, role, content[:4000]),
            )
            self._conn.execute(
                "UPDATE ai_conversations SET last_activity_at = datetime('now') WHERE id = ?", (conversation_id,)
            )

    def messages_after(self, conversation_id: int, after_id: int = 0) -> list[tuple[int, str, str]]:
        """(id, rôle, texte) des messages postérieurs à ``after_id`` (1.24.0 : résumé des conversations longues)."""
        rows = self._conn.execute(
            "SELECT id, role, content FROM ai_conversation_messages WHERE conversation_id = ? AND id > ? ORDER BY id",
            (conversation_id, after_id),
        ).fetchall()
        return [(int(r["id"]), r["role"], r["content"]) for r in rows]

    def history(self, conversation_id: int, limit: int = 10) -> list[tuple[str, str]]:
        rows = self._conn.execute(
            "SELECT role, content FROM ai_conversation_messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
        return [(r["role"], r["content"]) for r in reversed(rows)]

    def purge_inactive(self, days: int) -> int:
        """Efface l'historique des conversations inactives depuis ``days`` jours (durée de conservation prévue)."""
        with self._conn:
            ids = [r["id"] for r in self._conn.execute(
                "SELECT id FROM ai_conversations WHERE last_activity_at < datetime('now', ?)", (f"-{int(days)} days",)
            )]
            for conv_id in ids:
                self._conn.execute("DELETE FROM ai_conversation_messages WHERE conversation_id = ?", (conv_id,))
                # 1.24.0 : le résumé et les faits notés suivent la même durée de conservation que les messages.
                self._conn.execute("DELETE FROM ai_conversation_state WHERE conversation_id = ?", (conv_id,))
                self._conn.execute("DELETE FROM ai_conversations WHERE id = ?", (conv_id,))
        return len(ids)

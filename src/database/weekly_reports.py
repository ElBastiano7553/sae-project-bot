"""Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0) : point de reprise et journal des passages.

Aucun contenu de message n'est stocké : seulement des identifiants, des dates, des compteurs et des états.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.database.connection import Database

RUNNING, DONE, EMPTY, FAILED, INTERRUPTED = "running", "done", "empty", "failed", "interrupted"


@dataclass(frozen=True)
class Checkpoint:
    guild_id: int
    channel_id: int
    last_message_id: int | None
    last_run_at: str | None  # UTC, AAAA-MM-JJ HH:MM:SS
    last_slot: str | None  # créneau traité (UTC, même format)


@dataclass(frozen=True)
class WeeklyRun:
    id: int
    guild_id: int
    channel_id: int
    slot: str | None
    trigger: str
    triggered_by: int | None
    status: str
    period_start: str | None
    period_end: str | None
    message_count: int
    author_count: int
    image_count: int
    ai_status: str | None
    dm_status: str | None
    announce_message_id: int | None
    thread_id: int | None
    error: str | None
    started_at: str
    finished_at: str | None


def _run(r) -> WeeklyRun:
    return WeeklyRun(
        r["id"], r["guild_id"], r["channel_id"], r["slot"], r["trigger"], r["triggered_by"], r["status"], r["period_start"],
        r["period_end"], r["message_count"], r["author_count"], r["image_count"], r["ai_status"], r["dm_status"],
        r["announce_message_id"], r["thread_id"], r["error"], r["started_at"], r["finished_at"],
    )


class WeeklyReportRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    # --- Point de reprise ----------------------------------------------------------------------

    def checkpoint(self, guild_id: int, channel_id: int) -> Checkpoint | None:
        r = self._conn.execute(
            "SELECT * FROM weekly_report_checkpoints WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id)
        ).fetchone()
        if r is None:
            return None
        return Checkpoint(r["guild_id"], r["channel_id"], r["last_message_id"], r["last_run_at"], r["last_slot"])

    def latest_checkpoint(self, guild_id: int) -> Checkpoint | None:
        r = self._conn.execute(
            "SELECT * FROM weekly_report_checkpoints WHERE guild_id = ? ORDER BY updated_at DESC LIMIT 1", (guild_id,)
        ).fetchone()
        if r is None:
            return None
        return Checkpoint(r["guild_id"], r["channel_id"], r["last_message_id"], r["last_run_at"], r["last_slot"])

    def save_checkpoint(
        self, guild_id: int, channel_id: int, *, last_message_id: int | None, last_run_at: str | None, last_slot: str | None
    ) -> None:
        """Enregistre le point de reprise. Le dernier message lu ne recule jamais (``MAX``)."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO weekly_report_checkpoints (guild_id, channel_id, last_message_id, last_run_at, last_slot)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (guild_id, channel_id) DO UPDATE SET
                    last_message_id = CASE
                        WHEN excluded.last_message_id IS NULL THEN last_message_id
                        WHEN last_message_id IS NULL THEN excluded.last_message_id
                        ELSE MAX(last_message_id, excluded.last_message_id) END,
                    last_run_at = COALESCE(excluded.last_run_at, last_run_at),
                    last_slot = CASE
                        WHEN excluded.last_slot IS NULL THEN last_slot
                        WHEN last_slot IS NULL THEN excluded.last_slot
                        ELSE MAX(last_slot, excluded.last_slot) END,
                    updated_at = datetime('now')
                """,
                (guild_id, channel_id, last_message_id, last_run_at, last_slot),
            )

    # --- Journal --------------------------------------------------------------------------------

    def start_run(self, guild_id: int, channel_id: int, *, slot: str | None, trigger: str, triggered_by: int | None,
                  started_at: str | None = None) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO weekly_report_runs (guild_id, channel_id, slot, trigger, triggered_by, started_at) "
                "VALUES (?, ?, ?, ?, ?, COALESCE(?, datetime('now')))",
                (guild_id, channel_id, slot, trigger, triggered_by, started_at),
            )
            return int(cur.lastrowid)

    def update_run(self, run_id: int, **fields: object) -> None:
        allowed = {
            "period_start", "period_end", "message_count", "author_count", "image_count", "ai_status", "dm_status",
            "announce_message_id", "thread_id", "error",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"colonnes inconnues : {', '.join(sorted(unknown))}")
        if not fields:
            return
        names = list(fields)
        with self._conn:
            self._conn.execute(
                f"UPDATE weekly_report_runs SET {', '.join(f'{n} = ?' for n in names)} WHERE id = ?",
                (*[fields[n] for n in names], run_id),
            )

    def finish_run(self, run_id: int, status: str, *, error: str | None = None) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE weekly_report_runs SET status = ?, error = COALESCE(?, error), finished_at = datetime('now') WHERE id = ?",
                (status, error, run_id),
            )

    def get(self, run_id: int) -> WeeklyRun | None:
        r = self._conn.execute("SELECT * FROM weekly_report_runs WHERE id = ?", (run_id,)).fetchone()
        return _run(r) if r else None

    def recent(self, guild_id: int, limit: int = 5) -> list[WeeklyRun]:
        rows = self._conn.execute(
            "SELECT * FROM weekly_report_runs WHERE guild_id = ? ORDER BY id DESC LIMIT ?", (guild_id, limit)
        ).fetchall()
        return [_run(r) for r in rows]

    def failed_attempts(self, guild_id: int, slot: str) -> tuple[int, str | None]:
        """(nombre d'échecs pour ce créneau, date du dernier essai) : limite les nouvelles tentatives automatiques."""
        r = self._conn.execute(
            """
            SELECT COUNT(*) AS n, MAX(started_at) AS last FROM weekly_report_runs
            WHERE guild_id = ? AND slot = ? AND trigger = 'auto' AND status IN ('failed', 'interrupted')
            """,
            (guild_id, slot),
        ).fetchone()
        return int(r["n"]), r["last"]

    def recover_interrupted(self) -> int:
        """Passages restés « running » (arrêt du bot en plein passage) : notés interrompus au démarrage."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE weekly_report_runs SET status = 'interrupted', finished_at = datetime('now'), "
                "error = COALESCE(error, 'bot arrêté pendant le passage') WHERE status = 'running'"
            )
            return cur.rowcount

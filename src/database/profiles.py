"""Profils des membres (v21, 1.23.0) : seul endroit avec le SQL des profils.

L'identifiant Discord est la clé ; chaque modification enregistre l'ancienne et la nouvelle valeur dans
``member_profile_history`` (dans la même transaction). Les permissions sont décidées par le service.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from src.database.connection import Database

# Colonnes modifiables (liste fermée : jamais un nom de colonne venu de l'extérieur).
COLUMNS = (
    "display_name", "role", "role_status", "responsibilities", "missions_current", "missions_done",
    "skills", "interests", "availability", "visibility",
)


@dataclass(frozen=True)
class ProfileRow:
    user_id: int
    display_name: str
    role: str
    role_status: str
    responsibilities: str
    missions_current: str
    missions_done: str
    skills: str
    interests: str
    availability: str
    visibility: str
    updated_at: str


@dataclass(frozen=True)
class ProfileChange:
    user_id: int
    field: str
    old_value: str | None
    new_value: str | None
    changed_by: int
    changed_by_name: str
    changed_at: str


def _row(row: sqlite3.Row) -> ProfileRow:
    return ProfileRow(int(row["user_id"]), *(row[c] for c in COLUMNS), row["updated_at"])


class ProfileRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    def get(self, user_id: int) -> ProfileRow | None:
        row = self._conn.execute("SELECT * FROM member_profiles WHERE user_id = ?", (int(user_id),)).fetchone()
        return _row(row) if row else None

    def all(self) -> list[ProfileRow]:
        rows = self._conn.execute("SELECT * FROM member_profiles ORDER BY display_name COLLATE NOCASE, user_id").fetchall()
        return [_row(r) for r in rows]

    def set_field(self, user_id: int, column: str, value: str, changed_by: int, changed_by_name: str) -> bool:
        """Écrit une colonne (profil créé au besoin) et note le changement. Faux si la valeur était déjà celle-là."""
        if column not in COLUMNS:
            raise ValueError(f"Colonne de profil inconnue : {column}")
        with self._conn:
            self._conn.execute("INSERT OR IGNORE INTO member_profiles (user_id) VALUES (?)", (int(user_id),))
            old = self._conn.execute(f"SELECT {column} FROM member_profiles WHERE user_id = ?", (int(user_id),)).fetchone()[0]
            if old == value:
                return False
            self._conn.execute(
                f"UPDATE member_profiles SET {column} = ?, updated_at = datetime('now') WHERE user_id = ?",
                (value, int(user_id)),
            )
            self._conn.execute(
                "INSERT INTO member_profile_history (user_id, field, old_value, new_value, changed_by, changed_by_name) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (int(user_id), column, old, value, int(changed_by), changed_by_name[:100]),
            )
        return True

    def history(self, user_id: int, limit: int = 20) -> list[ProfileChange]:
        rows = self._conn.execute(
            "SELECT * FROM member_profile_history WHERE user_id = ? ORDER BY id DESC LIMIT ?", (int(user_id), int(limit)),
        ).fetchall()
        return [ProfileChange(int(r["user_id"]), r["field"], r["old_value"], r["new_value"], int(r["changed_by"]),
                              r["changed_by_name"], r["changed_at"]) for r in rows]

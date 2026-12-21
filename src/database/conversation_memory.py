"""Conversation continue (v22, 1.24.0) : messages des fils déjà pris en charge, état des conversations longues et
propositions de modification du suivi préparées par l'IA. Seul endroit avec ce SQL.

Les écritures concurrentes sont vérifiées dans la requête elle-même : un message n'est réclamé qu'une fois
(``INSERT OR IGNORE`` sur son identifiant Discord) ; une proposition ne change d'état que depuis l'état attendu
(``UPDATE … WHERE status = 'pending'``) : deux administrateurs qui cliquent en même temps ne valident qu'une fois.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from src.database.connection import Database


@dataclass(frozen=True)
class ConversationState:
    summary: str
    notes: str
    summarized_upto: int


@dataclass(frozen=True)
class Proposal:
    id: int
    guild_id: int | None
    thread_id: int
    source_message_id: int
    informant_id: int
    informant_name: str
    category: str
    summary: str
    current_text: str
    new_text: str
    change_ids: tuple[int, ...]
    status: str
    decided_by: int | None
    decider: str | None
    decided_at: str | None
    decision_note: str
    sheet_write: str
    panel_message_id: int | None
    created_at: str


def _proposal(row) -> Proposal:
    data = {k: row[k] for k in row.keys()}
    data["change_ids"] = tuple(int(i) for i in json.loads(data["change_ids"] or "[]"))
    return Proposal(**data)


class ConversationMemoryRepository:
    def __init__(self, db: Database) -> None:
        self._conn = db.conn

    # --- Messages des fils -------------------------------------------------------------

    def claim_message(self, message_id: int, conversation_id: int, author_id: int) -> bool:
        """Vrai pour le premier qui réclame ce message ; faux s'il est déjà pris en charge (jamais traité deux fois)."""
        with self._conn:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO ai_thread_messages (message_id, conversation_id, author_id) VALUES (?, ?, ?)",
                (int(message_id), int(conversation_id), int(author_id)),
            )
        return cursor.rowcount == 1

    def finish_message(self, message_id: int, status: str) -> None:
        with self._conn:
            self._conn.execute("UPDATE ai_thread_messages SET status = ? WHERE message_id = ? AND status = 'en_cours'",
                               (status, int(message_id)))

    # --- État des conversations longues -----------------------------------------------

    def state(self, conversation_id: int) -> ConversationState:
        row = self._conn.execute(
            "SELECT summary, notes, summarized_upto FROM ai_conversation_state WHERE conversation_id = ?", (int(conversation_id),)
        ).fetchone()
        return ConversationState(row["summary"], row["notes"], int(row["summarized_upto"])) if row else ConversationState("", "", 0)

    def save_summary(self, conversation_id: int, summary: str, upto: int) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO ai_conversation_state (conversation_id, summary, summarized_upto) VALUES (?, ?, ?) "
                "ON CONFLICT (conversation_id) DO UPDATE SET summary = excluded.summary, "
                "summarized_upto = excluded.summarized_upto, updated_at = datetime('now')",
                (int(conversation_id), summary[:4000], int(upto)),
            )

    def add_note(self, conversation_id: int, note: str, *, max_chars: int = 3000) -> None:
        """Fait important de la conversation (correction, décision annoncée) : jamais résumé, gardé tel quel."""
        current = self.state(conversation_id).notes
        lines = [line for line in current.splitlines() if line.strip()]
        lines.append(note.strip()[:300])
        while len("\n".join(lines)) > max_chars and len(lines) > 1:
            lines.pop(0)  # les plus anciens d'abord, au-delà de la limite
        with self._conn:
            self._conn.execute(
                "INSERT INTO ai_conversation_state (conversation_id, notes) VALUES (?, ?) "
                "ON CONFLICT (conversation_id) DO UPDATE SET notes = excluded.notes, updated_at = datetime('now')",
                (int(conversation_id), "\n".join(lines)),
            )

    # --- Propositions ------------------------------------------------------------------

    def create_proposal(self, *, guild_id: int | None, thread_id: int, source_message_id: int, informant_id: int,
                        informant_name: str, category: str, summary: str, current_text: str, new_text: str,
                        change_ids: list[int]) -> Proposal:
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO ai_proposals (guild_id, thread_id, source_message_id, informant_id, informant_name, category, "
                "summary, current_text, new_text, change_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, int(thread_id), int(source_message_id), int(informant_id), informant_name[:100], category[:40],
                 summary[:500], current_text[:1500], new_text[:1500], json.dumps(change_ids)),
            )
        return self.proposal(cursor.lastrowid)  # type: ignore[return-value]

    def proposal(self, proposal_id: int) -> Proposal | None:
        row = self._conn.execute("SELECT * FROM ai_proposals WHERE id = ?", (int(proposal_id),)).fetchone()
        return _proposal(row) if row else None

    def set_panel(self, proposal_id: int, message_id: int) -> None:
        with self._conn:
            self._conn.execute("UPDATE ai_proposals SET panel_message_id = ? WHERE id = ?", (int(message_id), int(proposal_id)))

    def decide(self, proposal_id: int, status: str, decided_by: int, decider: str, note: str = "") -> bool:
        """Passe une proposition en attente à ``status`` ; faux si elle a déjà été traitée (double clic, deux admins)."""
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE ai_proposals SET status = ?, decided_by = ?, decider = ?, decided_at = datetime('now'), "
                "decision_note = ? WHERE id = ? AND status IN ('pending', 'clarify')",
                (status, int(decided_by), decider[:100], note[:500], int(proposal_id)),
            )
        return cursor.rowcount == 1

    def mark_clarify(self, proposal_id: int, by: int, name: str, note: str) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE ai_proposals SET status = 'clarify', decision_note = ? WHERE id = ? AND status = 'pending'",
                (f"{name} ({by}) : {note}"[:500], int(proposal_id)),
            )
        return cursor.rowcount == 1

    def add_decision_note(self, proposal_id: int, note: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE ai_proposals SET decision_note = TRIM(decision_note || ' ' || ?) WHERE id = ?",
                (note[:400], int(proposal_id)),
            )

    def append_change(self, proposal_id: int, change_id: int) -> None:
        """Ajoute une modification déjà appliquée (ligne de CHANGELOG) au lot de la proposition."""
        proposal = self.proposal(proposal_id)
        if proposal is None:
            return
        with self._conn:
            self._conn.execute("UPDATE ai_proposals SET change_ids = ? WHERE id = ?",
                               (json.dumps([*proposal.change_ids, int(change_id)]), int(proposal_id)))

    def pending(self, limit: int = 20) -> list[Proposal]:
        rows = self._conn.execute(
            "SELECT * FROM ai_proposals WHERE status IN ('pending', 'clarify') ORDER BY id LIMIT ?", (int(limit),)
        ).fetchall()
        return [_proposal(r) for r in rows]

    def unwritten(self) -> list[Proposal]:
        """Propositions validées, appliquées au suivi de Samae mais pas encore présentes dans le Google Sheet."""
        rows = self._conn.execute(
            "SELECT * FROM ai_proposals WHERE status = 'approved' AND sheet_write = 'non_ecrite' ORDER BY id"
        ).fetchall()
        return [_proposal(r) for r in rows]

    def mark_written(self, proposal_id: int, how: str) -> None:
        with self._conn:
            self._conn.execute("UPDATE ai_proposals SET sheet_write = ? WHERE id = ? AND sheet_write = 'non_ecrite'",
                               (how, int(proposal_id)))

"""Synchronisation automatique du Google Sheet (1.24.0) : empreinte, panne, fichier tronqué, concurrence, attente
croissante et protection des propositions validées pas encore écrites dans le Sheet. Données fictives."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest

from src.ai.fake import FakeProvider
from src.database import Database
from src.database.ai import AIConversationRepository
from src.database.conversation_memory import ConversationMemoryRepository
from src.database.repositories import AIRequestRepository, KeyValueRepository
from src.services.ai_assistant import AIAssistant
from src.services.conversation import ConversationService
from src.services.meetings import Actor
from src.services.tracker import TrackerService
from src.services.tracker_sync import TrackerSync
from src.tracker.google import GoogleSheetError
from tests.conversation_fixture import lunasteh_like

ADMIN = Actor(1, "Admin", True, 42)
MEMBER = Actor(2, "Membre", False, 42)
NOW = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.UTC)


class Source:
    def __init__(self, data: bytes) -> None:
        self.data, self.error, self.calls, self.delay = data, None, 0, 0.0

    async def __call__(self) -> bytes:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.data


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "sae_bot.sqlite3")
    tracker = TrackerService(db, tmp_path / "tracker")
    memory = ConversationMemoryRepository(db)
    source = Source(lunasteh_like())
    clock = {"now": NOW}
    sync = TrackerSync(tracker, KeyValueRepository(db), memory, source, interval_minutes=10, now=lambda: clock["now"])
    yield sync, tracker, source, memory, clock, db
    db.close()


async def test_first_sync_imports_then_unchanged_content_is_not_reimported(env):
    sync, tracker, source, *_ = env
    first = await sync.run_once()
    assert first.changed and tracker.repo.get_row("DECISIONS", "DEC-002") is not None
    imports = tracker.repo.last_import().id
    second = await sync.run_once()
    assert not second.changed and "inchangé" in second.message
    assert tracker.repo.last_import().id == imports  # aucun nouvel import
    state = sync.state()
    assert state.last_result == "inchangé" and state.last_success_at and state.rows > 0


async def test_a_change_in_the_sheet_is_detected_and_imported(env):
    sync, tracker, source, *_ = env
    await sync.run_once()
    source.data = lunasteh_like(weapon="L'arme est un fouet.", extra_question=True)
    result = await sync.run_once()
    assert result.changed and result.counts["new"] == 1 and result.counts["changed"] == 1
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["Décision prise"] == "L'arme est un fouet."
    assert tracker.repo.get_row("OPEN_QUESTIONS", "Q-003") is not None


async def test_google_outage_keeps_the_last_valid_copy_and_backs_off(env):
    sync, tracker, source, _, clock, _ = env
    await sync.run_once()
    assert sync.next_delay_seconds() == 600
    source.error = GoogleSheetError("Google Sheet injoignable")
    result = await sync.run_once()
    assert not result.changed and "dernière copie valide est conservée" in result.message
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["Décision prise"] == "L'arme est une lance évolutive."
    assert sync.state().failures == 1 and sync.next_delay_seconds() == 1200
    for _ in range(5):
        await sync.run_once()
    assert sync.next_delay_seconds() == 3600  # plafond d'une heure
    assert sync.freshness_note() == ""  # dernière réussite il y a moins d'une heure
    clock["now"] = NOW + dt.timedelta(hours=2)
    assert "ne sont peut-être pas à jour" in sync.freshness_note()
    source.error = None
    await sync.run_once()
    assert sync.state().failures == 0 and sync.freshness_note() == ""


async def test_truncated_or_invalid_download_never_replaces_the_valid_copy(env):
    sync, tracker, source, *_ = env
    await sync.run_once()
    before = tracker.repo.last_import().id
    source.data = lunasteh_like(weapon="L'arme est un fouet.")[:5000]  # zip coupé
    result = await sync.run_once()
    assert not result.changed and "Synchronisation impossible" in result.message
    assert tracker.repo.last_import().id == before
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["Décision prise"] == "L'arme est une lance évolutive."


async def test_concurrent_syncs_never_run_twice(env):
    sync, tracker, source, *_ = env
    source.delay = 0.05
    first, second = await asyncio.gather(sync.run_once(), sync.run_once())
    assert source.calls == 1
    assert sorted([first.changed, second.changed]) == [False, True]
    assert "déjà en cours" in (second.message if first.changed else first.message)


async def test_validated_proposal_not_yet_in_the_sheet_survives_resync(env, tmp_path):
    sync, tracker, source, memory, _, db = env
    await sync.run_once()
    conversations = AIConversationRepository(db)
    provider = FakeProvider(["Ok.", json.dumps({
        "categorie": "decision_confirmee", "certitude": "haute", "sujet": "Arme du joueur",
        "nouvelle_information": "L'arme principale est un couteau lançable.", "decisions_remplacees": ["DEC-002"],
        "questions_resolues": [], "ancienne_information": "", "precision_a_demander": ""})])
    assistant = AIAssistant(provider, AIRequestRepository(db), daily_limit=10, cooldown_seconds=0)
    from src.services.knowledge import tracker_passages
    service = ConversationService(conversations, memory, assistant, tracker,
                                  lambda q, u: tracker_passages(tracker.all_views()))
    conv = conversations.open(500, 42, MEMBER.user_id)
    turn = await service.handle(conv, MEMBER, 1, "On a décidé : l'arme est un couteau lançable")
    service.approve(turn.proposal.id, ADMIN)
    # Deux synchronisations plus tard (le Sheet n'a pas été modifié à la main), l'état validé est toujours là.
    source.data = lunasteh_like(extra_question=True)
    await sync.run_once()
    source.data = lunasteh_like(extra_question=False)
    await sync.run_once()
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["État de la décision"] == "REMPLACÉE"
    assert tracker.repo.get_row("DECISIONS", "DEC-003") is not None
    assert memory.proposal(turn.proposal.id).sheet_write == "non_ecrite"


async def test_a_new_export_with_the_same_content_is_not_reimported(env):
    """Google produit un fichier différent à chaque export : seule l'empreinte du contenu compte."""
    import io
    import zipfile

    sync, tracker, source, *_ = env
    await sync.run_once()
    imports = tracker.repo.last_import().id
    rebuilt = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(source.data)) as original, zipfile.ZipFile(rebuilt, "w") as copy:
        for item in original.infolist():
            item.date_time = (2027, 1, 1, 0, 0, 0)  # autres dates internes : autres octets
            copy.writestr(item, original.read(item.filename))
    assert rebuilt.getvalue() != source.data
    source.data = rebuilt.getvalue()
    result = await sync.run_once()
    assert not result.changed and tracker.repo.last_import().id == imports

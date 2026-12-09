"""IA locale (1.20.0) : migration v19, file de tâches persistante et worker IA."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from src.ai.base import AIError, AIUnavailable
from src.database import Database
from src.database.ai import AIConversationRepository, AIJobRepository
from src.database.connection import MIGRATIONS
from src.services.ai_worker import AIWorker
from src.services.meeting_minutes import NotReady


@pytest.fixture
def jobs(db):
    return AIJobRepository(db)


def test_migration_v19_only_creates_tables(tmp_path):
    assert len(MIGRATIONS) >= 19
    statements = [part.strip().split()[0].upper() for part in MIGRATIONS[18].split(";") if part.strip()]
    assert set(statements) == {"CREATE"}  # création seulement : ni DROP, ni DELETE, ni UPDATE, ni ALTER
    db = Database(tmp_path / "samae.sqlite3")
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"ai_jobs", "ai_meeting_minutes", "ai_conversations", "ai_conversation_messages"} <= tables
    assert db.schema_version == len(MIGRATIONS)
    db.close()


def test_creation_and_no_duplicates(jobs):
    first = jobs.enqueue("compte_rendu", "compte_rendu:1", meeting_id=None, payload={"x": 1})
    assert first is not None and jobs.get(first).status == "pending" and jobs.get(first).data == {"x": 1}
    assert jobs.enqueue("compte_rendu", "compte_rendu:1") is None  # déjà en attente
    job = jobs.claim_next()
    assert job.id == first and job.status == "running" and job.attempts == 1
    assert jobs.enqueue("compte_rendu", "compte_rendu:1") is None  # déjà en cours
    jobs.complete(first, "minutes:1")
    assert jobs.enqueue("compte_rendu", "compte_rendu:1", once=True) is None  # une seule fois automatiquement
    assert jobs.enqueue("compte_rendu", "compte_rendu:1") is not None  # relance manuelle possible


def test_unique_index_blocks_duplicates_even_without_the_guard(db, jobs):
    jobs.enqueue("k", "cle")
    with pytest.raises(sqlite3.IntegrityError):
        with db.conn:
            db.conn.execute("INSERT INTO ai_jobs (kind, dedup_key) VALUES ('k', 'cle')")


def test_sequential_execution_one_running_at_most(jobs):
    a, b = jobs.enqueue("k", "a"), jobs.enqueue("k", "b")
    assert jobs.claim_next().id == a
    assert jobs.claim_next() is None  # b attend : une tâche est déjà en cours
    jobs.complete(a)
    assert jobs.claim_next().id == b


def test_priority_order(jobs):
    low = jobs.enqueue("k", "bas", priority=20)
    high = jobs.enqueue("k", "haut", priority=1)
    assert jobs.claim_next().id == high
    jobs.complete(high)
    assert jobs.claim_next().id == low


def test_failure_then_retry_then_definitive_failure(jobs):
    job_id = jobs.enqueue("k", "a", max_attempts=2)
    jobs.claim_next()
    assert jobs.fail(job_id, "moteur indisponible", retry_in_seconds=0) == "pending"
    job = jobs.claim_next()
    assert job.attempts == 2
    assert jobs.fail(job_id, "moteur indisponible", retry_in_seconds=0) == "failed"
    assert jobs.get(job_id).status == "failed" and jobs.get(job_id).error == "moteur indisponible"


def test_retry_waits_before_running_again(jobs):
    job_id = jobs.enqueue("k", "a")
    jobs.claim_next()
    jobs.fail(job_id, "x", retry_in_seconds=3600)
    assert jobs.claim_next() is None and jobs.get(job_id).status == "pending"


def test_restart_recovers_interrupted_jobs(tmp_path):
    path = tmp_path / "samae.sqlite3"
    db = Database(path)
    repo = AIJobRepository(db)
    alive = repo.enqueue("k", "a", max_attempts=3)
    repo.claim_next()
    db.close()  # Samae s'arrête en plein calcul
    db = Database(path)
    repo = AIJobRepository(db)
    assert repo.get(alive).status == "running"
    recovered = repo.recover_interrupted()
    assert [j.id for j in recovered] == [alive] and repo.get(alive).status == "pending"
    assert repo.claim_next().id == alive and repo.get(alive).attempts == 2
    db.close()


def test_restart_closes_jobs_that_used_all_attempts(jobs):
    job_id = jobs.enqueue("k", "a", max_attempts=1)
    jobs.claim_next()
    jobs.recover_interrupted()
    assert jobs.get(job_id).status == "failed" and "interrompue" in jobs.get(job_id).error


def test_postpone_does_not_count_an_attempt(jobs):
    job_id = jobs.enqueue("k", "a")
    jobs.claim_next()
    assert jobs.postpone(job_id, 0, "enregistrement en cours")
    job = jobs.get(job_id)
    assert job.status == "pending" and job.attempts == 0 and job.progress == "enregistrement en cours"


# --- Worker -----------------------------------------------------------------------------------


async def test_worker_runs_a_job_and_reports_progress(jobs):
    seen = []

    async def handler(job, progress):
        progress("morceau 1/1")
        seen.append(jobs.get(job.id).progress)
        return "minutes:7"

    done = []

    async def on_done(job, result):
        done.append((job.status, result))

    worker = AIWorker(jobs, {"k": handler}, on_done=on_done)
    job_id = jobs.enqueue("k", "a")
    assert await worker.run_once()
    assert seen == ["morceau 1/1"] and jobs.get(job_id).status == "completed" and done == [("completed", "minutes:7")]
    assert not await worker.run_once()  # file vide


async def test_worker_never_runs_during_a_recording(jobs):
    calls = []

    async def handler(job, progress):
        calls.append(job.id)

    recording = True
    worker = AIWorker(jobs, {"k": handler}, is_recording=lambda: recording)
    jobs.enqueue("k", "a")
    assert not await worker.run_once() and calls == [] and jobs.by_status("pending")
    recording = False
    assert await worker.run_once() and len(calls) == 1


async def test_worker_retries_temporary_errors(jobs):
    async def handler(job, progress):
        raise AIUnavailable("Le moteur d'IA local est injoignable.")

    worker = AIWorker(jobs, {"k": handler})
    job_id = jobs.enqueue("k", "a", max_attempts=2)
    await worker.run_once()
    job = jobs.get(job_id)
    assert job.status == "pending" and "injoignable" in job.error and worker.last_error


async def test_worker_retries_unusable_answers_then_fails(jobs):
    async def handler(job, progress):
        raise AIError("L'IA n'a pas renvoyé un JSON valide.")

    worker = AIWorker(jobs, {"k": handler})
    job_id = jobs.enqueue("k", "a", max_attempts=1)
    await worker.run_once()
    assert jobs.get(job_id).status == "failed"


async def test_worker_postpones_or_abandons_on_not_ready(jobs):
    async def later(job, progress):
        raise NotReady("enregistrement en cours", retry=True)

    async def never(job, progress):
        raise NotReady("réunion annulée", retry=False)

    worker = AIWorker(jobs, {"later": later, "never": never})
    a = jobs.enqueue("later", "a")
    await worker.run_once()
    assert jobs.get(a).status == "pending" and jobs.get(a).attempts == 0
    b = jobs.enqueue("never", "b", priority=0)
    await worker.run_once()
    assert jobs.get(b).status == "failed" and "annulée" in jobs.get(b).error


async def test_worker_survives_unexpected_errors_and_unknown_kinds(jobs):
    async def boom(job, progress):
        raise RuntimeError("bug")

    worker = AIWorker(jobs, {"k": boom})
    a = jobs.enqueue("k", "a")
    await worker.run_once()
    assert jobs.get(a).status == "pending" and "RuntimeError" in jobs.get(a).error
    b = jobs.enqueue("inconnu", "b", priority=0)
    await worker.run_once()
    assert jobs.get(b).status == "failed"


async def test_worker_loop_processes_sequentially_without_blocking(jobs):
    running = 0
    peak = 0
    finished = []

    async def handler(job, progress):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        finished.append(job.id)

    worker = AIWorker(jobs, {"k": handler}, poll_seconds=0.01)
    ids = [jobs.enqueue("k", f"j{i}") for i in range(3)]
    worker.start()
    ticks = 0
    while len(finished) < 3 and ticks < 300:
        ticks += 1  # la boucle asyncio reste disponible pendant le traitement
        await asyncio.sleep(0.01)
    await worker.stop()
    assert finished == ids and peak == 1 and ticks > 1


# --- Conversations ----------------------------------------------------------------------------


def test_conversation_history_and_expiry(db):
    repo = AIConversationRepository(db)
    conv = repo.open(555, 42, 1)
    assert repo.open(555, 42, 1).id == conv.id
    for i in range(12):
        repo.add(conv.id, "user" if i % 2 == 0 else "assistant", f"m{i}")
    assert [c for _, c in repo.history(conv.id)] == [f"m{i}" for i in range(2, 12)]
    assert repo.by_thread(555, active_days=7) is not None
    db.conn.execute("UPDATE ai_conversations SET last_activity_at = datetime('now', '-8 days')")
    assert repo.by_thread(555, active_days=7) is None
    assert repo.purge_inactive(7) == 1 and repo.by_thread(555, active_days=None) is None

"""Banc d'essai de l'IA locale (1.20.0) : pseudonymisation, score de fidélité, refus d'un moteur distant."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.ai import bench
from src.database import Database
from src.database.meeting_recordings import MeetingRecordingRepository
from src.database.meetings import MeetingRepository
from src.services.meeting_minutes import Item

EXAMPLE = Path(__file__).resolve().parents[1] / "bench" / "exemple-synthetique.json"


def test_pseudonymize_replaces_speakers_and_spoken_names():
    segments = [{"time": "10:00:00", "speaker": "Romain", "text": "Léa, tu fais le menu ?"},
                {"time": "10:00:05", "speaker": "Léa", "text": "Oui, avec romain."}]
    out, table = bench.pseudonymize(segments)
    assert [s["speaker"] for s in out] == ["Membre A", "Membre B"]
    joined = json.dumps(out, ensure_ascii=False)
    assert "Romain" not in joined and "romain" not in joined and "Léa" not in joined and table["Léa"] == "Membre B"


def test_export_is_read_only_and_pseudonymized(tmp_path):
    path = tmp_path / "samae.sqlite3"
    db = Database(path)
    meeting_id = MeetingRepository(db).create(title="Secret", description="", objectives="", leader=(2, "Léa"),
                                              participants=[(3, "Bob")], steps=[], planned_minutes=None, channel_id=None,
                                              created_by=(2, "Léa"), guild_id=1)
    repo = MeetingRecordingRepository(db)
    rec = repo.start(meeting_id=meeting_id, guild_id=1, voice_channel_id=5, actor=(1, "Admin"))
    repo.add_segment(recording_id=rec, seq=1, user_id=3, speaker_name="Bob", started_at="2026-12-07 10:00:00.000",
                     duration_ms=1000, language="fr", text="Léa valide le plan.")
    db.close()
    case = bench.export_meeting(path, meeting_id)
    assert case["segments"] == [{"time": "10:00:00", "speaker": "Membre A", "text": "Personne 2 valide le plan."}]
    assert "Secret" not in json.dumps(case, ensure_ascii=False) and case["reference"]["decisions"] == []


def test_score_against_reference_counts_hits_and_inventions():
    merged = {
        "decisions_a_confirmer": [Item("decisions_a_confirmer", "Garder le moteur actuel", "on garde le moteur actuel", "18:02:10", "A")],
        "actions": [Item("actions", "Corriger la caméra", "je m'occupe de corriger la caméra", "18:03:00", "B", "Membre B", "jeudi"),
                    Item("actions", "Écrire la doc", "écrire la doc du projet", "18:06:00", "B", "Membre Z", "non précisé")],
        "propositions": [], "questions": [],
    }
    reference = json.loads(EXAMPLE.read_text(encoding="utf-8"))["reference"]
    score = bench.score_against_reference(merged, reference)
    assert score["decisions"] == {"attendus": 1, "retrouves": 1, "en_trop": 0}
    assert score["actions"]["retrouves"] == 1 and score["actions"]["en_trop"] == 1
    assert score["responsables_inventes"] == 1 and score["propositions"]["retrouves"] == 0


def test_example_case_is_valid_and_marked_synthetic():
    case = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert "SYNTHÉTIQUE" in case["titre"] and len(bench.case_turns(case)) == 8


def test_measure_refuses_a_remote_engine():
    with pytest.raises(SystemExit, match="moteur local"):
        bench.main(["mesurer", "--modele", "m", "--url", "http://ollama.exemple.fr/v1", "--cas", str(EXAMPLE)])


async def test_measure_runs_end_to_end_against_a_fake_local_engine(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    extraction = {"points": [], "propositions": [], "questions": [], "informations": [],
                  "decisions_a_confirmer": [{"texte": "Garder le moteur actuel", "horodatage": "18:02:10",
                                             "citation": "on garde le moteur actuel jusqu'à la soutenance"}],
                  "actions": [{"texte": "Corriger la caméra", "citation": "Je m'occupe de corriger la caméra pour jeudi",
                               "horodatage": "18:03:00", "responsable": "Membre B", "echeance": "jeudi"}]}

    async def chat(request):
        body = await request.json()
        content = json.dumps(extraction) if "response_format" in body else "Une réponse."
        return web.json_response({"model": "m", "choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    async def generate(request):
        return web.json_response({"prompt_eval_count": 100, "prompt_eval_duration": 2e9, "eval_count": 50,
                                  "eval_duration": 10e9, "total_duration": 12e9})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_post("/api/generate", generate)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        args = bench.argparse.Namespace(modele="m", url=f"http://127.0.0.1:{server.port}/v1", cas=[str(EXAMPLE)],
                                        morceau=9000, timeout=10.0)
        report = await bench.measure(args)
    finally:
        await server.close()
    assert report["vitesse"] == {"lecture_tokens_s": 50.0, "generation_tokens_s": 5.0, "duree_totale_s": 12.0}
    case = report["cas"][0]
    assert case["citations_verifiees"] == 2 and case["exactitude_citations"] == 1.0
    assert case["fidelite"]["decisions"]["retrouves"] == 1 and case["fidelite"]["responsables_inventes"] == 0

"""Context Manager (1.23.0) : priorités, historique, budget en jetons, comptage, fiabilité du suivi."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from src.services.context_manager import ContextManager, TokenCounter, estimate_tokens, source_block
from src.services.knowledge import Passage, tracker_passages, tracker_reliability


class WordCounter(TokenCounter):
    """Un jeton par mot : budgets faciles à vérifier sans le vocabulaire du modèle."""

    def __init__(self):
        super().__init__(None)

    @property
    def method(self):
        return "exact"

    def count(self, text):
        return len(text.split())


def row(sheet, key, title, status, **data):
    return SimpleNamespace(sheet=sheet, key=key, title=title, status=status, data={"Nom": title, **data})


ROWS = [
    row("DASHBOARD", "ligne-5", "Arme", "", Total="12"),
    row("CHANGELOG", "ligne-3", "Arme du joueur ajoutée", "", Détail="arme du joueur ajoutée au suivi"),
    row("FEATURES", "FEAT-010", "Arme unique", "À DISCUTER", Description="arme du joueur utilisable en mêlée"),
    row("DECISIONS", "DEC-005", "Arme du joueur", "ACTIVE", Décision="arme du joueur ambivalente"),
    row("DECISIONS", "DEC-000", "Ancienne arme du joueur", "REMPLACÉE", Décision="arme du joueur à deux mains"),
]


@pytest.mark.parametrize(("sheet", "status", "expected"), [
    ("DECISIONS", "ACTIVE", "décision validée"),
    ("DECISIONS", "REMPLACÉE", "obsolète (décision remplacée)"),
    ("FEATURES", "VALIDÉ", "validé par l'équipe (validé)"),
    ("FEATURES", "À DISCUTER", "proposition non validée (à discuter)"),
    ("FEATURES", "ABANDONNÉ", "obsolète (abandonné)"),
    ("OPEN_QUESTIONS", "OUVERTE", "question ouverte"),
    ("OPEN_QUESTIONS", "RÉSOLUE", "question résolue"),
    ("CHANGELOG", "", "historique des modifications"),
])
def test_tracker_reliability_follows_the_status(sheet, status, expected):
    assert tracker_reliability(sheet, status) == expected


def test_dashboard_is_never_a_source_and_history_comes_last():
    passages = {p.source.split(" › ")[2].split(" · ")[0]: p for p in tracker_passages(ROWS)}
    assert "ligne-5" not in passages  # DASHBOARD
    assert passages["ligne-3"].priority == 0 and passages["DEC-005"].priority == 3 and passages["DEC-000"].priority == 0


def test_decisions_come_first_and_history_only_when_asked():
    manager = ContextManager(WordCounter(), 1_000)
    plan = manager.select("Quelle est l'arme du joueur ?", tracker_passages(ROWS))
    sources = [p.source for p in plan.passages]
    assert sources[0].startswith("Suivi › DECISIONS › DEC-005")
    assert not any("CHANGELOG" in s or "DEC-000" in s for s in sources)  # historique et obsolète écartés
    assert plan.history_skipped == 2
    asked = manager.select("Quand l'arme du joueur a-t-elle été modifiée ? historique", tracker_passages(ROWS))
    assert any("CHANGELOG" in p.source for p in asked.passages)


def test_budget_is_respected_with_the_exact_prompt_form():
    passages = [Passage(f"doc{i}.md › arme du joueur", "arme du joueur " + "mot " * 40) for i in range(10)]
    manager = ContextManager(WordCounter(), 300)
    plan = manager.select("arme du joueur", passages)
    assert plan.tokens <= 300 and plan.over_budget == 10 - len(plan.passages) > 0
    assert plan.tokens == sum(len(source_block(i, p).split()) for i, p in enumerate(plan.passages, 1))


def test_pinned_passages_come_first_and_count_in_the_budget():
    pinned = [Passage("Samae › votre profil (Maxime)", "Rôle : principal contributeur", reliability="profil")]
    plan = ContextManager(WordCounter(), 1_000).select("arme du joueur", tracker_passages(ROWS), pinned=pinned)
    assert plan.passages[0] is pinned[0]


def test_trace_is_logged_without_the_question(caplog):
    with caplog.at_level(logging.INFO, logger="src.services.context_manager"):
        ContextManager(WordCounter(), 1_000).select("arme du joueur secrète", tracker_passages(ROWS))
    message = caplog.records[-1].getMessage()
    assert "DECISIONS 1" in message and "jetons (exact)" in message and "secrète" not in message


def test_without_vocabulary_the_estimate_is_cautious(tmp_path):
    counter = TokenCounter(tmp_path / "absent.json")
    assert counter.method == "estimation" and "absent" in counter.problem
    # Mesuré sur le VPS : 6 000 caractères de suivi = 2 038 jetons ; l'estimation doit surestimer.
    assert counter.count("é" * 6000) == estimate_tokens("é" * 6000) >= 2_038


def test_unreadable_vocabulary_falls_back_to_the_estimate(tmp_path):
    path = tmp_path / "tokenizer.json"
    path.write_text("pas du json", encoding="utf-8")
    counter = TokenCounter(path)
    assert counter.count("bonjour") == estimate_tokens("bonjour") and counter.method == "estimation"


def test_source_block_shows_reliability():
    block = source_block(2, Passage("Suivi › DECISIONS › DEC-002 · Moteur", "Pygame", reliability="décision validée"))
    assert block.startswith('<source id="2" titre="Suivi › DECISIONS › DEC-002 · Moteur" fiabilite="décision validée">')

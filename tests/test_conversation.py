"""Conversation continue (1.24.0) : contexte du projet à chaque message, continuité, résumé, détection des
corrections et propositions validées par un administrateur. Données fictives uniquement."""

from __future__ import annotations

import asyncio
import json

import pytest

from src.ai.fake import FakeProvider
from src.database import Database
from src.database.ai import AIConversationRepository
from src.database.conversation_memory import ConversationMemoryRepository
from src.database.repositories import AIRequestRepository
from src.services.ai_assistant import AIAssistant
from src.services.conversation import CUES, SUMMARY_TRIGGER, ConversationError, ConversationService
from src.services.knowledge import Passage, normalize, tracker_passages
from src.services.meetings import Actor, PermissionDenied
from src.services.tracker import TrackerService
from tests.conversation_fixture import lunasteh_like

ADMIN = Actor(1, "Admin A", True, 42)
ADMIN2 = Actor(3, "Admin B", True, 42)
MEMBER = Actor(2, "Membre", False, 42)
OTHER = Actor(4, "Autre membre", False, 42)


def analysis(**fields) -> str:
    base = {"categorie": "discussion", "certitude": "haute", "sujet": "", "nouvelle_information": "",
            "ancienne_information": "", "decisions_remplacees": [], "questions_resolues": [], "precision_a_demander": ""}
    return json.dumps({**base, **fields}, ensure_ascii=False)


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "sae_bot.sqlite3")
    tracker = TrackerService(db, tmp_path / "tracker")
    tracker.apply_import(lunasteh_like(), "essai.xlsx", ADMIN)
    provider = FakeProvider([])
    assistant = AIAssistant(provider, AIRequestRepository(db), daily_limit=100, cooldown_seconds=0)
    seen: list[str] = []

    def passages(question: str, user_id):
        seen.append(question)
        assert user_id is None  # jamais les champs privés des profils dans un fil visible par l'équipe
        words = set(normalize(question).split())
        return [p for p in tracker_passages(tracker.all_views()) if words & set(normalize(p.text).split()) - {"le", "la", "l", "est"}][:6]

    conversations = AIConversationRepository(db)
    memory = ConversationMemoryRepository(db)
    service = ConversationService(conversations, memory, assistant, tracker, passages)
    yield service, provider, tracker, conversations, memory, seen
    db.close()


def open_thread(conversations, thread_id=500, user_id=2):
    return conversations.open(thread_id, 42, user_id)


async def test_each_message_goes_through_the_context_manager_and_keeps_the_topic(env):
    service, provider, _, conversations, _, seen = env
    conv = open_thread(conversations)
    service.seed(conv, "Membre", "Quelle est la mécanique de notre arme ?", "L'arme est une lance évolutive [1].")
    provider.replies = ["Une lance qui revient serait possible."]
    turn = await service.handle(conv, MEMBER, 1001, "Elle pourrait revenir automatiquement")
    # Le sujet en cours (« arme ») est ajouté à la recherche : la suite courte retrouve la décision sur l'arme.
    assert "arme" in seen[-1]
    system, prompt, _ = provider.calls[-1]
    assert "DEC-002" in prompt and "lance évolutive" in prompt
    assert "Quelle est la mécanique de notre arme" in prompt  # historique initial copié dans le fil
    assert turn.answer.startswith("Une lance") and turn.proposal is None
    # Pas d'indice de correction : aucun second appel d'IA (analyse).
    assert len(provider.calls) == 1
    history = conversations.history(conv.id)
    assert history[-2] == ("user", "Membre : Elle pourrait revenir automatiquement")


async def test_a_correction_becomes_a_pending_proposal_with_old_and_new_values(env):
    service, provider, tracker, conversations, memory, _ = env
    conv = open_thread(conversations)
    provider.replies = [
        analysis(categorie="correction", sujet="Arme du joueur", nouvelle_information="L'arme principale est un couteau lançable.",
                 ancienne_information="L'arme est une lance évolutive.", decisions_remplacees=["DEC-002", "DEC-999"],
                 questions_resolues=["Q-001"]),
    ]
    turn = await service.handle(conv, MEMBER, 1002, "Non, on a finalement décidé que l'arme serait un couteau lançable")
    proposal = turn.proposal
    assert proposal is not None and proposal.status == "pending"
    # Réponse fixe qui annonce la proposition : un seul appel d'IA (l'analyse), pas de réponse générée à côté.
    assert len(provider.calls) == 1 and turn.answer.startswith("Je comprends que tu corriges")
    assert f"#{proposal.id}" in turn.answer and "couteau lançable" in turn.answer
    assert turn.analysis.replaced == ("DEC-002",)  # DEC-999 n'existe pas : jamais repris
    assert turn.analysis.resolved == ("Q-001",)
    assert proposal.informant_id == MEMBER.user_id and proposal.thread_id == 500 and proposal.source_message_id == 1002
    lines = "\n".join(service.describe(proposal).lines)
    assert "DEC-003" in lines and "couteau lançable" in lines
    assert "ACTIVE → **REMPLACÉE**" in lines and "OUVERTE → **RÉSOLUE**" in lines
    # Rien n'est appliqué avant validation : le suivi garde l'ancienne décision active.
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["État de la décision"] == "ACTIVE"
    assert tracker.repo.get_row("DECISIONS", "DEC-003") is None
    # La correction est notée pour la suite de la conversation (jamais résumée).
    assert "couteau lançable" in memory.state(conv.id).notes


async def test_an_idea_is_not_turned_into_a_decision(env):
    service, provider, _, conversations, _, _ = env
    conv = open_thread(conversations)
    provider.replies = [analysis(categorie="proposition", sujet="Couteau aimanté",
                                                 nouvelle_information="Le couteau pourrait être aimanté.")]
    turn = await service.handle(conv, MEMBER, 1003, "C'est juste une idée : on pourrait le rendre aimanté")
    assert turn.proposal is not None and turn.proposal.category == "proposition"
    lines = "\n".join(service.describe(turn.proposal).lines)
    assert "IDEAS" in lines and "DECISIONS" not in lines and "pas comme décision" in turn.answer


async def test_ambiguous_messages_get_a_question_instead_of_a_proposal(env):
    service, provider, _, conversations, memory, _ = env
    conv = open_thread(conversations)
    provider.replies = [analysis(categorie="decision_potentielle", certitude="moyenne", sujet="Arme",
                                               nouvelle_information="L'arme est un arc.",
                                               precision_a_demander="Est-ce décidé par l'équipe ou une piste ?")]
    turn = await service.handle(conv, MEMBER, 1004, "Maintenant c'est un arc")
    assert turn.proposal is None and "décidé par l'équipe" in turn.answer  # la question tient lieu de réponse
    assert memory.pending() == [] and len(provider.calls) == 1


async def test_personal_information_is_never_written_to_the_tracker(env):
    service, provider, _, conversations, memory, _ = env
    conv = open_thread(conversations)
    provider.replies = [analysis(categorie="information_personnelle", nouvelle_information="")]
    turn = await service.handle(conv, MEMBER, 1005, "Mes dispos changent, je suis dispo le mardi")
    assert turn.proposal is None and "/profil" in turn.answer and memory.pending() == []


async def test_invalid_analysis_json_is_ignored_safely(env):
    service, provider, _, conversations, memory, _ = env
    conv = open_thread(conversations)
    provider.replies = ["pas du JSON du tout", "Réponse."]
    turn = await service.handle(conv, MEMBER, 1006, "On a décidé autre chose")
    assert turn.answer == "Réponse." and turn.proposal is None and memory.pending() == []
    provider.replies = [json.dumps({"categorie": "inconnue"}), "Réponse."]
    turn = await service.handle(conv, MEMBER, 1007, "On a décidé autre chose")
    assert turn.proposal is None


def test_cues_detect_corrections_but_not_plain_questions():
    for text in ("Ce n'est plus comme ça", "On a changé d'avis", "Finalement, on a décidé que", "Ajoute ça au game design",
                 "C'est désormais la règle officielle", "On n'a pas encore décidé, c'est juste une idée"):
        assert CUES.search(normalize(text)), text
    assert not CUES.search(normalize("Elle revient toute seule après le lancer"))


async def _proposal(service, provider, conversations, thread_id=500):
    conv = open_thread(conversations, thread_id)
    provider.replies = [analysis(categorie="decision_confirmee", sujet="Arme du joueur",
                                         nouvelle_information="L'arme principale est un couteau lançable.",
                                         decisions_remplacees=["DEC-002"], questions_resolues=["Q-001"])]
    turn = await service.handle(conv, MEMBER, 2000 + thread_id, "On a décidé en réunion : l'arme est un couteau lançable")
    return turn.proposal


async def test_admin_validation_applies_changes_keeps_old_decision_and_logs_changelog(env):
    service, provider, tracker, conversations, memory, _ = env
    proposal = await _proposal(service, provider, conversations)
    with pytest.raises(PermissionDenied):
        service.approve(proposal.id, MEMBER)
    assert memory.proposal(proposal.id).status == "pending"
    done = service.approve(proposal.id, ADMIN, thread_link="https://discord.com/channels/42/500/2500")
    assert done.status == "approved" and done.decided_by == ADMIN.user_id and done.decided_at
    assert done.sheet_write == "non_ecrite"  # jamais présenté comme écrit dans le Google Sheet
    old = tracker.repo.get_row("DECISIONS", "DEC-002")
    assert old is not None and old.data["État de la décision"] == "REMPLACÉE"  # conservée, pas supprimée
    new = tracker.repo.get_row("DECISIONS", "DEC-003")
    assert new.data["Décision prise"] == "L'arme principale est un couteau lançable."
    assert new.data["Remplace (ID décision)"] == "DEC-002" and new.data["État de la décision"] == "ACTIVE"
    assert tracker.repo.get_row("OPEN_QUESTIONS", "Q-001").data["Statut"] == "RÉSOLUE"
    log = [r for r in tracker.repo.all_rows() if r.sheet == "CHANGELOG" and "couteau" in r.data.get("Nouvelle information", "")]
    assert len(log) == 1
    entry = log[0].data
    assert entry["Type de modification"] == "Remplacement" and "Admin A" in entry["Origine de la modification"]
    assert "Membre" in entry["Origine de la modification"] and "discord.com/channels/42/500/2500" in entry["Origine de la modification"]
    assert len(done.change_ids) == len(proposal.change_ids) + 1  # ligne de CHANGELOG rattachée
    # Double validation : refusée, rien n'est réappliqué.
    with pytest.raises(ConversationError):
        service.approve(proposal.id, ADMIN2)
    with pytest.raises(ConversationError):
        service.reject(proposal.id, ADMIN2)


async def test_rejection_keeps_the_proposal_and_changes_nothing(env):
    service, provider, tracker, conversations, memory, _ = env
    proposal = await _proposal(service, provider, conversations)
    with pytest.raises(PermissionDenied):
        service.reject(proposal.id, MEMBER)
    done = service.reject(proposal.id, ADMIN, "Pas encore décidé")
    assert done.status == "rejected" and done.decision_note == "Pas encore décidé" and done.decider == "Admin A"
    assert tracker.repo.get_row("DECISIONS", "DEC-002").data["État de la décision"] == "ACTIVE"
    assert tracker.repo.get_row("DECISIONS", "DEC-003") is None
    assert memory.proposal(proposal.id) is not None  # gardée dans l'historique
    assert all(tracker.repo.change(i).status == "rejected" for i in proposal.change_ids)


async def test_clarification_request_then_validation(env):
    service, provider, _, conversations, memory, _ = env
    proposal = await _proposal(service, provider, conversations)
    with pytest.raises(PermissionDenied):
        service.ask_clarification(proposal.id, MEMBER, "?")
    asked = service.ask_clarification(proposal.id, ADMIN, "Décidé quand ?")
    assert asked.status == "clarify" and "Décidé quand ?" in asked.decision_note
    assert service.approve(proposal.id, ADMIN2).status == "approved"


async def test_concurrent_conversations_stay_isolated(env):
    service, provider, _, conversations, memory, _ = env
    a, b = open_thread(conversations, 600, MEMBER.user_id), open_thread(conversations, 700, OTHER.user_id)
    provider.replies = ["Réponse A.", "Réponse B."]
    await asyncio.gather(service.handle(a, MEMBER, 1, "Parlons du moteur"), service.handle(b, OTHER, 2, "Parlons de la résolution"))
    hist_a, hist_b = conversations.history(a.id), conversations.history(b.id)
    assert all("Autre membre" not in text for _, text in hist_a) and all("Membre :" not in text for _, text in hist_b)
    assert ("user", "Membre : Parlons du moteur") in hist_a and ("user", "Autre membre : Parlons de la résolution") in hist_b
    p_a = await _proposal(service, provider, conversations, 600)
    assert p_a.thread_id == 600 and memory.state(b.id).notes == ""


async def test_long_conversations_are_summarized_without_losing_noted_facts(env):
    service, provider, _, conversations, memory, _ = env
    conv = open_thread(conversations)
    await _proposal(service, provider, conversations)  # note : « couteau lançable »
    note = memory.state(conv.id).notes
    for i in range(SUMMARY_TRIGGER // 2 + 1):
        provider.replies = [f"Réponse {i}.", "Résumé : on parle de l'arme et de son retour automatique."]
        await service.handle(conv, MEMBER, 3000 + i, f"Suite numéro {i} sur le retour automatique")
    state = memory.state(conv.id)
    assert state.summary.startswith("Résumé") and state.summarized_upto > 0
    assert state.notes == note  # les faits notés ne sont jamais résumés
    provider.replies = ["Toujours le couteau."]
    await service.handle(conv, MEMBER, 4000, "Et avec l'arbre de compétences ?")
    _, prompt, _ = provider.calls[-1]
    assert "Résumé : on parle de l'arme" in prompt and "couteau lançable" in prompt


def test_message_claims_are_unique(env):
    _, _, _, conversations, memory, _ = env
    conv = open_thread(conversations)
    assert memory.claim_message(99, conv.id, 2) is True
    assert memory.claim_message(99, conv.id, 2) is False  # jamais traité deux fois


def test_analysis_ids_must_appear_in_the_sources_shown_to_the_ai(env):
    service, *_ = env
    shown = [Passage("Suivi › DECISIONS › DEC-001", "Le jeu utilise Pygame.")]  # seule source montrée
    result = service.validate_analysis(json.loads(analysis(categorie="correction", nouvelle_information="Godot",
                                                           decisions_remplacees=["DEC-001", "DEC-002"])), shown)
    assert result.replaced == ("DEC-001",)


async def test_analysis_sees_only_tracker_rows_and_is_counted_in_usage(env):
    service, provider, _, conversations, _, _ = env
    conv = open_thread(conversations)
    provider.replies = [analysis(categorie="hypothese", sujet="Arme"), "Réponse."]
    await service.handle(conv, MEMBER, 5000, "Peut-être que l'arme est une lance ?")
    system, prompt, _ = provider.calls[0]
    assert "<source titre=\"Suivi › DECISIONS › DEC-002" in prompt
    assert service.assistant.usage.usage_since("2000-01-01 00:00:00").requests == 2  # analyse + réponse


def test_checklists_are_not_project_knowledge():
    from src.services.knowledge import DOCS

    assert all(p.name != "test-manuel.md" for p in DOCS)

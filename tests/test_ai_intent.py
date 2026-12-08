"""/ia demande:… (1.20.0) : classement de la demande par l'IA locale, règles sûres et règles de secours."""

from __future__ import annotations

import json

import pytest

from src.ai.base import AIUnavailable
from src.ai.fake import FakeProvider
from src.services.ai_intent import Intent, classify, find_mr, guess_period, rule_intent
from tests.test_command_handlers import FakeInteraction, cog, embed_text


class Local(FakeProvider):
    name = "local"


def local(*replies):
    provider = Local(model="samae-qwen")
    provider.replies = [json.dumps(r) if isinstance(r, dict) else r for r in replies]
    return provider


@pytest.mark.parametrize("text, mr", [("relis la MR !12", 12), ("merge request 7 stp", 7), ("PR #31", 31),
                                      ("combien font 2 + 3", None), ("on se voit à 18h", None)])
def test_merge_request_number_comes_from_the_text_only(text, mr):
    assert find_mr(text) == mr


def test_period_words():
    assert guess_period("bilan GitLab du mois") == "30j"
    assert guess_period("qu'a-t-on fait cette semaine sur gitlab") == "7j"
    assert guess_period("activité d'aujourd'hui") == "24h"
    assert guess_period("bilan gitlab") is None


@pytest.mark.parametrize("text, category", [
    ("relis la MR !4", "relecture"),
    ("bilan des commits GitLab de la semaine", "bilan"),
    ("qu'a-t-on décidé à la dernière réunion ?", "reunion"),
    ("prépare notre prochaine réunion", "projet"),
    ("où en est le projet ?", "projet"),
    ("quelles idées sont en attente ?", "projet"),
    ("quand est la soutenance ?", "question"),
    ("combien font 2 + 3", "discuter"),
    ("explique-moi les décorateurs Python", "discuter"),
])
def test_rules_without_ai(text, category):
    assert rule_intent(text).category == category


async def test_ai_classifies_and_its_answer_is_used():
    provider = local({"categorie": "reunion", "periode": "aucune"})
    intent = await classify("qu'est-ce qui a été tranché pour la musique ?", provider)
    assert intent == Intent("reunion", by_ai=True)
    assert "<demande>" in provider.calls[0][1]


async def test_ai_period_kept_for_bilan_only():
    assert (await classify("activité gitlab du mois", local({"categorie": "bilan", "periode": "30j"}))).period == "30j"
    assert (await classify("parle-moi du mois", local({"categorie": "discuter", "periode": "30j"}))).period is None


async def test_merge_request_number_skips_the_ai():
    provider = local({"categorie": "discuter", "periode": "aucune"})
    assert await classify("relis !12", provider) == Intent("relecture", mr=12)
    assert provider.calls == []


async def test_ai_cannot_invent_a_merge_request_number():
    intent = await classify("relis ma merge request", local({"categorie": "relecture", "periode": "aucune"}))
    assert intent.category == "relecture" and intent.mr is None


@pytest.mark.parametrize("reply", ["pas du JSON", {"categorie": "pirater", "periode": "aucune"}, {"periode": "7j"}])
async def test_invalid_ai_answer_falls_back_to_rules(reply):
    intent = await classify("où en est le projet ?", local(reply))
    assert intent == Intent("projet")


async def test_unavailable_engine_falls_back_to_rules():
    class Down(Local):
        async def complete(self, *args, **kwargs):
            raise AIUnavailable("injoignable")

    assert await classify("combien font 2 + 3", Down(model="m")) == Intent("discuter")


async def test_external_provider_is_never_used_to_classify():
    class External(FakeProvider):
        name = "anthropic"

    provider = External(model="claude")
    assert (await classify("qu'a-t-on dit en réunion hier ?", provider)).category == "reunion"
    assert provider.calls == []


async def test_label_is_readable():
    assert Intent("relecture", mr=12).label == "relecture de merge request !12"
    assert Intent("bilan", period="7j").label == "bilan GitLab (7j)"


# --- Côté Discord ---------------------------------------------------------------------------------


@pytest.fixture
async def ai_bot(db):
    from tests.test_ai_local_discord import make_bot

    instance = await make_bot(db, AI_PROVIDER="fake")
    yield instance
    await instance.close()


async def test_ia_command_has_a_single_demande_option(ai_bot):
    command = ai_bot.tree.get_command("ia")
    assert [p.name for p in command.parameters] == ["demande"]


async def test_ia_routes_a_question_and_says_how_it_understood_it(ai_bot):
    ai_bot.ai_provider.replies = [json.dumps({"categorie": "question", "periode": "aucune"}), "Réponse de test [1]"]
    interaction = FakeInteraction(ai_bot)
    ai = cog(ai_bot, "AICog")
    await ai.ia.callback(ai, interaction, demande="Comment configurer les webhooks GitLab ?")
    sent = interaction.followup.sent[-1]
    assert "Compris comme" in sent["content"] and "question sur le projet" in sent["content"]
    assert "Réponse de test" in embed_text(sent["embed"]) and sent["ephemeral"]


async def test_ia_asks_for_the_merge_request_number(ai_bot):
    ai_bot.ai_provider.replies = [json.dumps({"categorie": "relecture", "periode": "aucune"})]
    interaction = FakeInteraction(ai_bot)
    ai = cog(ai_bot, "AICog")
    await ai.ia.callback(ai, interaction, demande="relis ma merge request")
    assert "donnez son numéro" in embed_text(interaction.followup.sent[-1]["embed"])


async def test_ia_routes_project_state_to_the_project_assistant(ai_bot):
    ai_bot.ai_provider.replies = [json.dumps({"categorie": "projet", "periode": "aucune"})]
    interaction = FakeInteraction(ai_bot)
    ai = cog(ai_bot, "AICog")
    await ai.ia.callback(ai, interaction, demande="quelles idées sont en attente ?")
    sent = interaction.followup.sent[-1]
    assert "état du projet" in sent["content"] and sent["ephemeral"]

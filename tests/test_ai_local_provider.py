"""IA locale (1.20.0) : fournisseur « local » (Ollama simulé), routage par tâche, réglages, créneau de calcul.

Aucun vrai Ollama ni réseau externe : le moteur est un petit serveur aiohttp local qui imite l'API
compatible OpenAI (``/v1/chat/completions``).
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.ai import AIError, AIRouter, AIUnavailable, build_provider, build_router
from src.ai.anthropic_provider import AnthropicProvider
from src.ai.fake import FakeProvider
from src.ai.gate import BACKGROUND, INTERACTIVE, InferenceGate
from src.ai.local_provider import LocalProvider, parse_json_object
from src.ai.routing import SENSITIVE_TASKS, TASKS
from src.config import Settings
from src.database.repositories import AIRequestRepository
from src.services.ai_assistant import AIAssistant

SECRET_TEXT = "Transcription confidentielle : le boss final s'appelle Nyx"


def completion(text: str, *, finish: str = "stop", model: str = "qwen-test") -> dict:
    return {"model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30}}


class FakeOllama:
    """Imite /v1/chat/completions ; ``behaviour`` choisit la réponse."""

    def __init__(self) -> None:
        self.behaviour = "ok"
        self.requests: list[dict] = []
        self.reply = "Bonjour depuis le modèle local."

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/v1/chat/completions", self.chat)
        return app

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        self.requests.append(body)
        b = self.behaviour
        if b == "slow":
            await asyncio.sleep(2)
        if b == "500":
            return web.Response(status=503, text="busy")
        if b == "404":
            return web.json_response({"error": "model not found"}, status=404)
        if b == "malformed":
            return web.Response(text="<html>pas du JSON</html>", content_type="text/html")
        if b == "no_choices":
            return web.json_response({"model": "x", "choices": []})
        if b == "empty":
            return web.json_response(completion("   "))
        if b == "reasoning_only":  # Qwen3.5 avec réflexion : tout part dans « reasoning », « content » vide
            data = completion("", finish="length")
            data["choices"][0]["message"]["reasoning"] = "Réfléchissons d'abord à la question…"
            return web.json_response(data)
        if b == "length":
            return web.json_response(completion('{"points": [', finish="length"))
        if b == "huge":
            return web.json_response(completion("x" * 50_000))
        if b == "stream":
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(request)
            for part in ("Bon", "jour", " !"):
                chunk = {"model": "qwen-test", "choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}]}
                await resp.write(f"data: {json.dumps(chunk)}\n\n".encode())
            end = {"model": "qwen-test", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            await resp.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())
            await resp.write_eof()
            return resp
        return web.json_response(completion(self.reply))


@pytest.fixture
async def ollama():
    fake = FakeOllama()
    server = TestServer(fake.app(), host="127.0.0.1")
    await server.start_server()
    fake.url = f"http://127.0.0.1:{server.port}/v1"
    yield fake
    await server.close()


@pytest.fixture
async def provider(ollama):
    p = LocalProvider("qwen-test", base_url=ollama.url, timeout=1.0, max_prompt_chars=5_000, max_response_chars=10_000)
    yield p
    await p.close()


# --- Fournisseur local --------------------------------------------------------------------


async def test_successful_completion(provider, ollama):
    response = await provider.complete("consignes", "question", max_tokens=100)
    assert response.text == "Bonjour depuis le modèle local." and response.model == "qwen-test"
    assert (response.input_tokens, response.output_tokens, response.truncated) == (120, 30, False)
    sent = ollama.requests[0]
    assert sent["model"] == "qwen-test" and sent["stream"] is False and sent["max_tokens"] == 100
    assert sent["messages"][0] == {"role": "system", "content": "consignes"}


async def test_server_unavailable_is_a_temporary_error():
    # Serveur qui coupe chaque connexion aussitôt : erreur de connexion immédiate sur tous les
    # systèmes (un port fermé met ~2 s à être refusé sous Windows et finit en « délai dépassé »).
    async def hang_up(reader, writer):
        writer.close()

    server = await asyncio.start_server(hang_up, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    p = LocalProvider("qwen-test", base_url=f"http://127.0.0.1:{port}/v1", timeout=10.0)
    try:
        with pytest.raises(AIUnavailable, match="injoignable"):
            await p.complete("s", "p", max_tokens=10)
    finally:
        await p.close()
        server.close()
        await server.wait_closed()

async def test_busy_server_is_a_temporary_error(provider, ollama):
    ollama.behaviour = "500"
    with pytest.raises(AIUnavailable):
        await provider.complete("s", "p", max_tokens=10)


async def test_unknown_model_is_explained(provider, ollama):
    ollama.behaviour = "404"
    with pytest.raises(AIError, match="AI_LOCAL_MODEL") as info:
        await provider.complete("s", "p", max_tokens=10)
    assert not isinstance(info.value, AIUnavailable)


async def test_timeout(provider, ollama):
    ollama.behaviour = "slow"
    with pytest.raises(AIUnavailable, match="trop de temps"):
        await provider.complete("s", "p", max_tokens=10)


@pytest.mark.parametrize("behaviour", ["malformed", "no_choices", "empty"])
async def test_malformed_responses(provider, ollama, behaviour):
    ollama.behaviour = behaviour
    with pytest.raises(AIError):
        await provider.complete("s", "p", max_tokens=10)


async def test_invalid_json_is_refused(provider, ollama):
    ollama.reply = "Voici le compte rendu : pas de JSON"
    with pytest.raises(AIError, match="JSON"):
        await provider.complete_json("s", "p", schema={"type": "object"}, max_tokens=10)


async def test_json_that_is_not_an_object_is_refused(provider, ollama):
    ollama.reply = "[1, 2, 3]"
    with pytest.raises(AIError, match="objet JSON"):
        await provider.complete_json("s", "p", schema={"type": "object"}, max_tokens=10)


async def test_valid_json_and_schema_is_sent(provider, ollama):
    ollama.reply = '```json\n{"resume": "ok"}\n```'
    value, _ = await provider.complete_json("s", "p", schema={"type": "object", "properties": {}}, max_tokens=10)
    assert value == {"resume": "ok"}
    fmt = ollama.requests[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["schema"] == {"type": "object", "properties": {}}


async def test_json_object_mode(ollama):
    p = LocalProvider("qwen-test", base_url=ollama.url, json_mode="object")
    ollama.reply = '{"a": 1}'
    try:
        await p.complete_json("s", "p", schema={}, max_tokens=10)
    finally:
        await p.close()
    assert ollama.requests[0]["response_format"] == {"type": "json_object"}


async def test_incomplete_json_response_is_refused(provider, ollama):
    ollama.behaviour = "length"
    with pytest.raises(AIError, match="incomplète"):
        await provider.complete_json("s", "p", schema={}, max_tokens=10)


async def test_truncated_text_is_flagged(provider, ollama):
    ollama.behaviour = "length"
    response = await provider.complete("s", "p", max_tokens=10)
    assert response.truncated


async def test_too_long_response_is_refused(provider, ollama):
    ollama.behaviour = "huge"
    with pytest.raises(AIError, match="trop longue"):
        await provider.complete("s", "p", max_tokens=10)


async def test_too_long_prompt_is_refused_before_sending(provider, ollama):
    with pytest.raises(AIError, match="AI_LOCAL_MAX_PROMPT_CHARS"):
        await provider.complete("s", "x" * 6_000, max_tokens=10)
    assert ollama.requests == []


async def test_streaming_gives_progressive_text(provider, ollama):
    ollama.behaviour = "stream"
    seen: list[str] = []

    async def on_text(text: str) -> None:
        seen.append(text)

    response = await provider.stream("s", "p", max_tokens=10, on_text=on_text)
    assert response.text == "Bonjour !" and seen == ["Bon", "Bonjour", "Bonjour !"]
    assert ollama.requests[0]["stream"] is True


async def test_logs_never_contain_prompt_or_answer(provider, ollama, caplog):
    ollama.reply = "Réponse secrète du modèle"
    with caplog.at_level(logging.DEBUG):
        await provider.complete(SECRET_TEXT, SECRET_TEXT, max_tokens=10)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "Nyx" not in joined and "secrète" not in joined and "qwen-test" in joined


def test_parse_json_object():
    assert parse_json_object('{"a": [1]}') == {"a": [1]}
    with pytest.raises(AIError):
        parse_json_object("{a: 1}")


# --- Réglages -----------------------------------------------------------------------------


def settings(**env: str) -> Settings:
    return Settings.from_env({"DISCORD_GUILD_ID": "42", **env}, require_token=False)


def test_local_provider_settings():
    s = settings(AI_PROVIDER="local", AI_LOCAL_MODEL="samae-qwen")
    assert s.ai_enabled and s.ai_config_error is None
    assert s.ai_local_think is False and build_router(s).local.think is False
    assert settings(AI_PROVIDER="local", AI_LOCAL_MODEL="m", AI_LOCAL_THINK="true").ai_local_think is True
    assert (s.ai_local_url, s.ai_local_model, s.ai_external_tasks) == ("http://127.0.0.1:11434/v1", "samae-qwen", ())
    assert not s.ai_minutes_enabled and s.ai_local_timeout_seconds == 600


@pytest.mark.parametrize(
    "env, words",
    [
        ({"AI_PROVIDER": "local"}, "AI_LOCAL_MODEL"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_LOCAL_URL": "http://0.0.0.0:11434/v1"}, "jamais être joint"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_LOCAL_URL": "http://ollama.exemple.fr/v1"}, "jamais être joint"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_LOCAL_URL": "https://127.0.0.1:11434/v1"}, "jamais être joint"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_EXTERNAL_TASKS": "compte_rendu", "AI_API_KEY": "k" * 30},
         "ne quittent jamais"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_EXTERNAL_TASKS": "reunion", "AI_API_KEY": "k" * 30}, "ne quittent jamais"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_EXTERNAL_TASKS": "relecture"}, "AI_API_KEY"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_EXTERNAL_TASKS": "magie", "AI_API_KEY": "k" * 30}, "inconnues"),
        ({"AI_PROVIDER": "anthropic", "AI_API_KEY": "k" * 30, "AI_MINUTES_ENABLED": "true"}, "modèle local"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_LOCAL_TIMEOUT_SECONDS": "2"}, "AI_LOCAL_TIMEOUT_SECONDS"),
        ({"AI_PROVIDER": "local", "AI_LOCAL_MODEL": "m", "AI_LOCAL_THINK": "peut-être"}, "AI_LOCAL_THINK"),
    ],
)
def test_invalid_local_settings_disable_ai(env, words):
    s = settings(**env)
    assert s.ai_provider == "none" and words in s.ai_config_error


def test_local_ipv6_and_localhost_are_accepted():
    for url in ("http://[::1]:11434/v1", "http://localhost:11434/v1"):
        assert settings(AI_PROVIDER="local", AI_LOCAL_MODEL="m", AI_LOCAL_URL=url).ai_config_error is None


async def test_reasoning_is_disabled_by_default(provider, ollama):
    await provider.complete("s", "p", max_tokens=10)
    assert ollama.requests[-1]["reasoning_effort"] == "none"


async def test_reasoning_can_be_left_to_the_model(ollama):
    p = LocalProvider("qwen-test", base_url=ollama.url, timeout=1.0, think=True)
    try:
        await p.complete("s", "p", max_tokens=10)
    finally:
        await p.close()
    assert "reasoning_effort" not in ollama.requests[-1]


async def test_reasoning_without_answer_gives_a_clear_error(provider, ollama):
    ollama.behaviour = "reasoning_only"
    with pytest.raises(AIError, match="AI_LOCAL_THINK"):
        await provider.complete("s", "p", max_tokens=10)


# --- Routage ------------------------------------------------------------------------------


def test_router_defaults_to_local_and_never_sends_meetings_outside():
    s = settings(AI_PROVIDER="local", AI_LOCAL_MODEL="m", AI_API_KEY="k" * 30, AI_EXTERNAL_TASKS="relecture,bilan")
    router = build_router(s)
    assert router.for_task("question").name == "local"
    assert router.for_task("discuter").name == "local"
    assert router.for_task("relecture").name == "anthropic" and router.for_task("bilan").name == "anthropic"
    for task in SENSITIVE_TASKS:
        assert router.for_task(task).name == "local"


def test_legacy_anthropic_config_keeps_existing_behaviour_but_not_for_meetings():
    router = build_router(settings(AI_PROVIDER="anthropic", AI_API_KEY="k" * 30))
    for task in ("question", "bilan", "relecture", "projet", "discuter"):
        assert isinstance(router.for_task(task), AnthropicProvider)
    assert router.for_task("compte_rendu") is None and router.for_task("reunion") is None


def test_router_cannot_be_forced_to_route_sensitive_tasks_outside():
    external = FakeProvider()
    external.name = "anthropic"
    router = AIRouter(local=None, external=external, external_tasks=frozenset(TASKS), external_by_default=True)
    assert router.for_task("compte_rendu") is None and router.for_task("reunion") is None
    assert router.for_task("question") is external


def test_none_and_fake_routing():
    assert not build_router(settings()).enabled
    fake = build_router(settings(AI_PROVIDER="fake"))
    assert all(fake.for_task(t).name == "fake" for t in TASKS)
    with pytest.raises(ValueError):
        fake.for_task("inconnue")


def test_build_provider_compatibility():
    assert build_provider("none") is None
    assert build_provider("fake").name == "fake"
    assert build_provider("local", model="m").name == "local"
    assert build_provider("local") is None


# --- Créneau de calcul et assistant ---------------------------------------------------------


async def test_gate_runs_one_at_a_time_and_interactive_first():
    gate = InferenceGate()
    order: list[str] = []
    release = asyncio.Event()

    async def hold():
        async with gate.slot(BACKGROUND):
            order.append("fond-1")
            await release.wait()

    async def use(name: str, priority: int):
        async with gate.slot(priority):
            order.append(name)

    first = asyncio.create_task(hold())
    await asyncio.sleep(0)
    background = asyncio.create_task(use("fond-2", BACKGROUND))
    await asyncio.sleep(0)
    interactive = asyncio.create_task(use("ia", INTERACTIVE))
    await asyncio.sleep(0)
    assert gate.busy and gate.queue_position(INTERACTIVE) == 2
    release.set()
    await asyncio.gather(first, background, interactive)
    assert order == ["fond-1", "ia", "fond-2"] and not gate.busy


async def test_assistant_uses_router_per_task(db):
    local, external = FakeProvider(["local"], model="qwen"), FakeProvider(["externe"], model="claude")
    local.name, external.name = "local", "anthropic"
    router = AIRouter(local=local, external=external, external_tasks=frozenset({"relecture"}))
    assistant = AIAssistant(local, AIRequestRepository(db), daily_limit=10, cooldown_seconds=0, router=router,
                            gate=InferenceGate())
    answer = await assistant.discuss(1, "Salut", [("user", "avant"), ("assistant", "réponse")])
    assert answer.text == "local" and "<historique>" in local.calls[0][1] and "[membre] avant" in local.calls[0][1]
    answer = await assistant.meeting_question(2, "Qu'a-t-on décidé ?", [("Réunion #1 · compte rendu officiel", "Décision : X")])
    assert answer.sources == ("[1] Réunion #1 · compte rendu officiel",)
    assert external.calls == []  # les réunions ne partent jamais vers l'extérieur


async def test_assistant_refuses_when_task_has_no_provider(db):
    router = AIRouter(local=None, external=None)
    assistant = AIAssistant(None, AIRequestRepository(db), daily_limit=10, cooldown_seconds=0, router=router)
    with pytest.raises(AIError, match="pas configurée"):
        await assistant.discuss(1, "Salut", [])


async def test_discussion_history_is_limited_to_ten_messages(db):
    fake = FakeProvider(["ok"])
    assistant = AIAssistant(fake, AIRequestRepository(db), daily_limit=10, cooldown_seconds=0)
    history = [("user" if i % 2 == 0 else "assistant", f"message {i}") for i in range(25)]
    await assistant.discuss(1, "suite", history)
    prompt = fake.calls[0][1]
    assert "message 14" not in prompt and "message 15" in prompt and "message 24" in prompt

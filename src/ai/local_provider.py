"""Fournisseur « local » : modèle servi par Ollama sur la même machine, via son API compatible OpenAI.

* Adresse : ``AI_LOCAL_URL`` (``http://127.0.0.1:11434/v1`` par défaut). Seules les adresses de
  bouclage (127.0.0.1, ::1, localhost) sont acceptées par la configuration : le moteur d'IA n'est
  jamais joint à travers le réseau, et rien ne sort du serveur.
* Le texte envoyé (consignes, données) n'est jamais écrit dans les journaux : seulement le modèle,
  la durée, le nombre de tokens et le résultat.
* Taille des demandes bornée (``max_prompt_chars``) : au-delà, la demande est refusée avant l'envoi
  au lieu d'être coupée en silence (un appelant qui veut découper le fait lui-même, voir
  ``services.meeting_minutes``).
* Sorties JSON : ``complete_json`` demande une réponse conforme à un schéma (``response_format``) et
  vérifie elle-même que la réponse est un objet JSON valide ; le code appelant revérifie le contenu.
* Réponses progressives : ``stream`` lit la réponse au fil de l'eau (SSE) et appelle ``on_text`` avec
  le texte déjà reçu (l'appelant décide de la fréquence d'affichage).

Les réglages propres au CPU (nombre de threads, taille du contexte) ne passent pas par l'API compatible
OpenAI : ils sont fixés dans le Modelfile du modèle (voir docs/AI_LOCAL_DEPLOYMENT.md).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from src.ai.base import AIError, AIResponse, AIUnavailable

log = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:11434/v1"
DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_PROMPT_CHARS = 24_000
DEFAULT_MAX_RESPONSE_CHARS = 40_000
# Température basse : extraction fidèle plutôt que créativité.
TEMPERATURE = 0.2


class LocalProvider:
    name = "local"

    def __init__(
        self,
        model: str,
        *,
        base_url: str = DEFAULT_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
        max_response_chars: int = DEFAULT_MAX_RESPONSE_CHARS,
        json_mode: str = "schema",  # "schema" (response_format json_schema) ou "object" (json_object)
        think: bool = False,  # False : « réflexion » coupée (Qwen3.5… répond sinon dans un champ à part)
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_prompt_chars = max_prompt_chars
        self.max_response_chars = max_response_chars
        self.json_mode = json_mode
        self.think = think
        self._session = session
        self._own_session = session is None

    # --- Appels publics ------------------------------------------------------------------

    async def complete(self, system: str, prompt: str, *, max_tokens: int) -> AIResponse:
        return await self._chat(system, prompt, max_tokens=max_tokens)

    async def complete_json(self, system: str, prompt: str, *, schema: dict, max_tokens: int) -> tuple[dict, AIResponse]:
        """Réponse JSON (objet) ; ``AIError`` si la réponse n'est pas un objet JSON complet et valide."""
        if self.json_mode == "object":
            fmt: dict[str, Any] = {"type": "json_object"}
        else:
            fmt = {"type": "json_schema", "json_schema": {"name": "samae", "strict": True, "schema": schema}}
        response = await self._chat(system, prompt, max_tokens=max_tokens, response_format=fmt)
        if response.truncated:
            raise AIError("Réponse JSON incomplète : la limite de longueur a été atteinte.")
        return parse_json_object(response.text), response

    async def stream(
        self, system: str, prompt: str, *, max_tokens: int, on_text: Callable[[str], Awaitable[None]] | None = None
    ) -> AIResponse:
        """Comme ``complete``, mais lit la réponse au fil de l'eau ; ``on_text`` reçoit le texte cumulé."""
        self._check_prompt(system, prompt)
        payload = self._payload(system, prompt, max_tokens) | {"stream": True}
        started = time.monotonic()
        parts: list[str] = []
        finish = None
        model = self.model
        try:
            async with self._http().post(f"{self.base_url}/chat/completions", json=payload, timeout=self._timeout()) as resp:
                await self._check_status(resp)
                async for raw in resp.content:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                        choice = chunk["choices"][0]
                    except (ValueError, KeyError, IndexError, TypeError):
                        raise AIError("Réponse illisible du moteur d'IA local.") from None
                    model = chunk.get("model") or model
                    delta = (choice.get("delta") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        if sum(map(len, parts)) > self.max_response_chars:
                            raise AIError("Réponse de l'IA trop longue : elle a été interrompue.")
                        if on_text is not None:
                            await on_text("".join(parts))
                    finish = choice.get("finish_reason") or finish
        except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError) as exc:
            self._log("stream", started, "injoignable")
            raise AIUnavailable("Le moteur d'IA local est injoignable : réessayez plus tard.") from exc
        except asyncio.TimeoutError as exc:
            self._log("stream", started, "délai dépassé")
            raise AIUnavailable("Le moteur d'IA local a mis trop de temps à répondre.") from exc
        text = "".join(parts).strip()
        if not text:
            self._log("stream", started, "vide")
            raise AIError("L'IA locale n'a renvoyé aucun texte.")
        self._log("stream", started, "ok")
        return AIResponse(text=text, model=model, truncated=finish == "length")

    async def close(self) -> None:
        if self._session is not None and self._own_session:
            await self._session.close()
        self._session = None

    # --- Interne ----------------------------------------------------------------------------

    def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # trust_env=False : jamais de proxy système pour une adresse locale.
            self._session = aiohttp.ClientSession(trust_env=False)
            self._own_session = True
        return self._session

    def _timeout(self) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(total=self.timeout, connect=10)

    def _check_prompt(self, system: str, prompt: str) -> None:
        size = len(system) + len(prompt)
        if size > self.max_prompt_chars:
            raise AIError(
                f"Demande trop longue pour l'IA locale ({size} caractères, maximum {self.max_prompt_chars}, "
                "AI_LOCAL_MAX_PROMPT_CHARS)."
            )

    def _payload(self, system: str, prompt: str, max_tokens: int) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": TEMPERATURE,
            "stream": False,
        }
        if not self.think:
            # Les modèles « à réflexion » (Qwen3.5) dépensent sinon tout max_tokens dans « reasoning » et
            # laissent « content » vide ; Ollama ignore ce champ pour les modèles sans réflexion.
            payload["reasoning_effort"] = "none"
        return payload

    async def _check_status(self, resp: aiohttp.ClientResponse) -> None:
        if resp.status == 404:
            raise AIError(f"Modèle « {self.model} » introuvable dans le moteur d'IA local : vérifiez AI_LOCAL_MODEL.")
        if resp.status in (408, 429, 500, 502, 503, 504):
            raise AIUnavailable("Le moteur d'IA local est occupé ou indisponible : réessayez plus tard.")
        if resp.status >= 400:
            raise AIError(f"Le moteur d'IA local a refusé la demande (HTTP {resp.status}).")

    async def _chat(self, system: str, prompt: str, *, max_tokens: int, response_format: dict | None = None) -> AIResponse:
        self._check_prompt(system, prompt)
        payload = self._payload(system, prompt, max_tokens)
        if response_format is not None:
            payload["response_format"] = response_format
        started = time.monotonic()
        try:
            async with self._http().post(f"{self.base_url}/chat/completions", json=payload, timeout=self._timeout()) as resp:
                await self._check_status(resp)
                body = await resp.text()
        except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError) as exc:
            self._log("chat", started, "injoignable")
            raise AIUnavailable("Le moteur d'IA local est injoignable : réessayez plus tard.") from exc
        except asyncio.TimeoutError as exc:
            self._log("chat", started, "délai dépassé")
            raise AIUnavailable("Le moteur d'IA local a mis trop de temps à répondre.") from exc
        if len(body) > self.max_response_chars * 4:
            self._log("chat", started, "trop long")
            raise AIError("Réponse de l'IA trop longue : elle a été ignorée.")
        try:
            data = json.loads(body)
            choice = data["choices"][0]
            text = choice["message"]["content"]
            if not isinstance(text, str):
                raise TypeError
        except (ValueError, KeyError, IndexError, TypeError):
            self._log("chat", started, "malformée")
            raise AIError("Réponse illisible du moteur d'IA local.") from None
        text = text.strip()
        if not text:
            self._log("chat", started, "vide")
            if choice["message"].get("reasoning") or choice["message"].get("reasoning_content"):
                raise AIError(
                    "L'IA locale a seulement « réfléchi » sans répondre : laissez AI_LOCAL_THINK=false "
                    "ou augmentez la limite de longueur."
                )
            raise AIError("L'IA locale n'a renvoyé aucun texte.")
        if len(text) > self.max_response_chars:
            self._log("chat", started, "trop long")
            raise AIError("Réponse de l'IA trop longue : elle a été ignorée.")
        usage = data.get("usage") or {}
        response = AIResponse(
            text=text,
            model=str(data.get("model") or self.model),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            truncated=choice.get("finish_reason") == "length",
        )
        self._log("chat", started, "tronqué" if response.truncated else "ok", response)
        return response

    def _log(self, kind: str, started: float, result: str, response: AIResponse | None = None) -> None:
        # Jamais le texte de la demande ni de la réponse : seulement des mesures.
        tokens = f", {response.input_tokens}+{response.output_tokens} tokens" if response else ""
        log.info("IA locale (%s, %s) : %s en %.1f s%s", kind, self.model, result, time.monotonic() - started, tokens)


def parse_json_object(text: str) -> dict:
    """Objet JSON d'une réponse ; tolère un bloc ```json … ``` autour. ``AIError`` sinon."""
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    try:
        value = json.loads(raw)
    except ValueError:
        raise AIError("L'IA n'a pas renvoyé un JSON valide.") from None
    if not isinstance(value, dict):
        raise AIError("L'IA n'a pas renvoyé un objet JSON.")
    return value

"""Choix du fournisseur d'IA d'après les réglages."""

from __future__ import annotations

from typing import Any

from src.ai.base import AIProvider
from src.ai.routing import AIRouter

PROVIDERS = ("none", "local", "anthropic", "fake")


def build_provider(provider: str, api_key: str = "", model: str | None = None, **local: Any) -> AIProvider | None:
    """Retourne le fournisseur configuré, ou ``None`` si l'IA est désactivée.

    La validation (fournisseur connu, clé présente, adresse locale) est faite dans ``config.Settings``.
    ``local`` : options du fournisseur local (base_url, timeout, max_prompt_chars, json_mode).
    """
    if provider == "anthropic":
        from src.ai.anthropic_provider import AnthropicProvider

        return AnthropicProvider(api_key, model)
    if provider == "local":
        from src.ai.local_provider import LocalProvider

        if not model:
            return None
        return LocalProvider(model, **local)
    if provider == "fake":
        from src.ai.fake import FakeProvider

        return FakeProvider(model=model or "fake-model")
    return None


def build_router(settings: Any) -> AIRouter:
    """Fournisseurs et routage par tâche d'après ``Settings`` (aucun appel réseau ici)."""
    if settings.ai_provider == "none":
        return AIRouter()
    if settings.ai_provider == "fake":
        return AIRouter(fake=build_provider("fake", model=settings.ai_model))
    local = None
    if settings.ai_local_model:
        local = build_provider(
            "local", model=settings.ai_local_model, base_url=settings.ai_local_url,
            timeout=float(settings.ai_local_timeout_seconds), max_prompt_chars=settings.ai_local_max_prompt_chars,
            json_mode=settings.ai_local_json_mode, think=settings.ai_local_think,
        )
    external = None
    if settings.ai_api_key and (settings.ai_provider == "anthropic" or settings.ai_external_tasks):
        external = build_provider("anthropic", settings.ai_api_key, settings.ai_model)
    return AIRouter(
        local=local, external=external, external_tasks=frozenset(settings.ai_external_tasks),
        external_by_default=settings.ai_provider == "anthropic",
    )

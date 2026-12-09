"""Routage des tâches d'IA : quel fournisseur sert quelle action.

Règles (docs/AI_LOCAL_ARCHITECTURE.md) :

* par défaut, tout passe par le fournisseur **local** (Ollama sur le serveur) ;
* les tâches **sensibles** (comptes-rendus de réunion, questions sur les réunions) ne peuvent
  **jamais** être confiées à une API externe : aucun réglage ne le permet ;
* une API externe (Anthropic) ne sert qu'aux tâches listées explicitement dans ``AI_EXTERNAL_TASKS``,
  ou à toutes les tâches non sensibles si ``AI_PROVIDER=anthropic`` (comportement historique) ;
* ``AI_PROVIDER=fake`` répond à tout sans réseau (essais et tests).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.ai.base import AIProvider

# Tâches connues (clé de routage = nom de l'action /ia, ou tâche de fond).
TASKS = ("question", "discuter", "bilan", "relecture", "reunion", "compte_rendu", "projet", "hebdo")
# Données de réunion (transcriptions, comptes-rendus) et notes de l'équipe du salon #comptes-rendus (« hebdo »,
# 1.21.0) : jamais vers l'extérieur.
SENSITIVE_TASKS = frozenset({"reunion", "compte_rendu", "hebdo"})
EXTERNAL_PROVIDERS = frozenset({"anthropic"})


@dataclass
class AIRouter:
    local: AIProvider | None = None
    external: AIProvider | None = None
    fake: AIProvider | None = None
    external_tasks: frozenset[str] = frozenset()
    external_by_default: bool = False  # AI_PROVIDER=anthropic : comportement d'avant 1.20

    def __post_init__(self) -> None:
        # Garde-fou en plus de la validation de la configuration.
        self.external_tasks = frozenset(self.external_tasks) - SENSITIVE_TASKS

    def for_task(self, task: str) -> AIProvider | None:
        """Fournisseur à utiliser pour ``task`` ; ``None`` : IA indisponible pour cette tâche."""
        if task not in TASKS:
            raise ValueError(f"tâche d'IA inconnue : {task}")
        if self.fake is not None:
            return self.fake
        if task in SENSITIVE_TASKS:
            return self.local  # jamais d'externe, même si le local manque
        if self.external is not None and (task in self.external_tasks or self.external_by_default):
            return self.external
        return self.local

    def is_external(self, provider: AIProvider | None) -> bool:
        return provider is not None and getattr(provider, "name", "") in EXTERNAL_PROVIDERS

    @property
    def enabled(self) -> bool:
        return any(p is not None for p in (self.local, self.external, self.fake))

    def providers(self) -> list[AIProvider]:
        return [p for p in (self.local, self.external, self.fake) if p is not None]

    def describe(self) -> str:
        """Résumé lisible pour /etat (sans secret)."""
        parts = []
        for task in TASKS:
            provider = self.for_task(task)
            parts.append(f"{task} → {provider.name if provider else 'désactivé'}")
        return " ; ".join(parts)

    async def close(self) -> None:
        for provider in self.providers():
            await provider.close()

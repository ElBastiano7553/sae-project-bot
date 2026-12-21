"""Context Manager (1.23.0, docs/ai.md) : choisir ce que l'IA lit, dans un budget de jetons mesuré.

Le modèle local lit environ 20 jetons par seconde sur le VPS : chaque extrait inutile coûte du temps et
peut faire déborder la fenêtre de contexte. Pour une demande, le Context Manager :

1. part des extraits candidats (documents, mémoire du projet, suivi importé, profils) ;
2. garde ceux qui sont pertinents (``knowledge.scored``), les classe par pertinence puis par priorité
   (décisions avant propositions ; historique seulement si la question parle d'historique) ;
3. les ajoute tant que le **budget en jetons** (``AI_CONTEXT_TOKENS``) n'est pas atteint. Les jetons sont
   comptés exactement avec le vocabulaire du modèle (bibliothèque ``tokenizers`` et fichier
   ``tokenizer.json`` local, ``AI_TOKENIZER_PATH``) ; sans eux, une estimation prudente est utilisée et la
   trace le dit ;
4. note une trace dans le journal : nombre d'extraits par origine, jetons, méthode, extraits écartés
   (jamais le texte de la question ni des extraits).

Mesure du 21/12/2026 (VPS, Qwen 3.5 9B) : ``tokenizers`` donne exactement le nombre de jetons d'Ollama,
moins un écart constant de 9 à 10 jetons (gabarit de conversation) ; « caractères / 4 » sous-estimait de
26 à 39 %.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from src.services.knowledge import Passage, scored, terms

log = logging.getLogger(__name__)

DEFAULT_BUDGET_TOKENS = 1_200
MIN_BUDGET_TOKENS = 300
MAX_BUDGET_TOKENS = 6_000
MAX_SOURCES = 8
# Estimation sans vocabulaire : prudente (surestime). Mesuré : 2,5 caractères par jeton pour du code, 2,9 à 3,4
# pour du français ; 2,4 garde une marge.
CHARS_PER_TOKEN_ESTIMATE = 2.4
HISTORY_TERMS = terms("historique historiques modification modifications modifié changement changé quand date "
                      "ajouté ajout évolution dernières derniers récent récents changelog")


def source_block(index: int, passage: Passage) -> str:
    """Forme exacte d'un extrait dans le prompt de /ia (comptée telle quelle dans le budget)."""
    reliability = f' fiabilite="{passage.reliability}"' if passage.reliability else ""
    return f'<source id="{index}" titre="{passage.source}"{reliability}>\n{passage.text}\n</source>'


class TokenCounter:
    """Compte les jetons comme le modèle (``tokenizers`` + ``tokenizer.json`` local), sinon estime prudemment.

    Le vocabulaire n'est jamais téléchargé ici : il est déposé une fois sur le serveur (docs/ai.md). Le chargement
    (~1 s, ~100 Mo) est fait une seule fois, à la première demande ou au démarrage (``load``)."""

    def __init__(self, path: Path | str | None) -> None:
        self.path = Path(path) if path else None
        self._tokenizer = None
        self._tried = False
        self._lock = threading.Lock()
        self.problem = ""

    def load(self) -> None:
        with self._lock:
            if self._tried:
                return
            self._tried = True
            if self.path is None:
                self.problem = "AI_TOKENIZER_PATH vide"
                return
            if not self.path.is_file():
                self.problem = f"vocabulaire absent ({self.path.name})"
                return
            try:
                from tokenizers import Tokenizer  # dépendance facultative (requirements.txt)

                self._tokenizer = Tokenizer.from_file(str(self.path))
            except Exception as exc:  # bibliothèque absente ou fichier illisible : on estime
                self.problem = f"vocabulaire illisible ({type(exc).__name__})"
                log.warning("Comptage des jetons : %s, estimation utilisée", self.problem)

    @property
    def method(self) -> str:
        self.load()
        return "exact" if self._tokenizer is not None else "estimation"

    def count(self, text: str) -> int:
        self.load()
        if self._tokenizer is not None:
            return len(self._tokenizer.encode(text, add_special_tokens=False).ids)
        return estimate_tokens(text)


def estimate_tokens(text: str) -> int:
    return -(-len(text) * 10 // int(CHARS_PER_TOKEN_ESTIMATE * 10)) if text else 0


@dataclass(frozen=True)
class ContextPlan:
    passages: list[Passage]
    tokens: int  # jetons des extraits retenus, sous la forme exacte du prompt
    budget: int
    method: str  # "exact" ou "estimation"
    relevant: int  # extraits pertinents trouvés
    over_budget: int  # pertinents écartés faute de place
    history_skipped: int  # lignes d'historique écartées (question sans rapport avec l'historique)

    def trace(self, kind: str) -> str:
        origins = Counter(_origin(p) for p in self.passages)
        detail = ", ".join(f"{name} {n}" for name, n in origins.most_common()) or "aucun"
        return (f"Contexte {kind} : {len(self.passages)} extrait(s) ({detail}), {self.tokens}/{self.budget} jetons "
                f"({self.method}), {self.relevant} pertinent(s), {self.over_budget} écarté(s) faute de place, "
                f"{self.history_skipped} ligne(s) d'historique écartée(s)")


def _origin(passage: Passage) -> str:
    parts = passage.source.split(" › ")
    if parts[0] == "Suivi" and len(parts) > 1:
        return parts[1]
    if parts[0].startswith("docs/project-memory"):
        return "mémoire"
    if parts[0] == "Samae":
        return "profils"
    return parts[0].split("/")[0] if "/" in parts[0] else parts[0]


class ContextManager:
    def __init__(self, counter: TokenCounter, budget_tokens: int = DEFAULT_BUDGET_TOKENS, *, max_sources: int = MAX_SOURCES) -> None:
        self.counter = counter
        self.budget = max(MIN_BUDGET_TOKENS, min(MAX_BUDGET_TOKENS, int(budget_tokens)))
        self.max_sources = max_sources

    def select(self, question: str, candidates: list[Passage], *, pinned: list[Passage] = (), kind: str = "question") -> ContextPlan:
        """Extraits pour ``question`` : ``pinned`` d'abord (ex. le profil de la personne), puis les candidats."""
        history = bool(terms(question) & HISTORY_TERMS)
        found = scored(candidates, question)
        skipped = [p for _, p in found if p.priority <= 0 and not history]
        ranked = sorted(
            ((score, p) for score, p in found if p.priority > 0 or history),
            key=lambda item: -(item[0] + item[1].priority),
        )  # tri stable : à score égal, l'ordre de pertinence d'origine est gardé
        chosen: list[Passage] = []
        used = over = 0
        for passage in [*pinned, *(p for _, p in ranked)]:
            if len(chosen) >= self.max_sources:
                over += 1
                continue
            cost = self.counter.count(source_block(len(chosen) + 1, passage))
            if used + cost > self.budget:
                over += 1
                continue
            chosen.append(passage)
            used += cost
        plan = ContextPlan(chosen, used, self.budget, self.counter.method, len(found) + len(pinned), over, len(skipped))
        log.info(plan.trace(kind))
        return plan

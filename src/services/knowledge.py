"""Recherche documentaire simple pour /ia action:question : quels extraits envoyer à l'IA.

Sources, toutes locales et relues à chaque question :

* ``knowledge/*.md`` et ``*.txt`` : notes de l'équipe sur le projet (sujet, conventions,
  décisions…), à compléter librement ;
* ``config/planning.toml`` : échéances et prochaines étapes ;
* ``config/links.toml`` : liens renseignés ;
* ``content/messages/*.toml`` : règles et informations des messages permanents ;
* ``README.md`` et ``docs/*.md`` : documentation du bot lui-même.

La recherche compte les mots communs entre la question et chaque extrait (sans
accents ni majuscules, mots courants ignorés). Pas d'index ni de base vectorielle :
le volume d'une équipe de cinq reste petit, et le résultat est explicable.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from src.config import PROJECT_ROOT, LinkCatalog, Planning
from src.services.content import MessageTemplate

KNOWLEDGE_DIR = PROJECT_ROOT / "knowledge"
# Listes de vérification (1.24.0) : exemples fictifs (« on a décidé que… ») qui seraient lus comme des faits du projet.
DOCS_EXCLUDED = frozenset({"test-manuel.md"})
DOCS = (PROJECT_ROOT / "README.md",
        *sorted(p for p in (PROJECT_ROOT / "docs").glob("*.md") if p.name not in DOCS_EXCLUDED))
# Mémoire du projet (1.23.0) : faits, décisions et questions tenus à jour par l'équipe, avec leur statut.
PROJECT_MEMORY_DIR = PROJECT_ROOT / "docs" / "project-memory"
# Onglets du suivi : le DASHBOARD n'est que des calculs (jamais une source) ; le CHANGELOG ne sert qu'aux
# questions sur l'historique (il répète les autres onglets et prenait la place des vraies réponses).
SKIPPED_SHEETS = {"DASHBOARD"}
HISTORY_SHEETS = {"CHANGELOG"}
SHEET_PRIORITY = {"DECISIONS": 3}
CHUNK_CHARS = 1500
MAX_FILE_BYTES = 200_000
MAX_PASSAGES = 6
STOPWORDS = set(
    """
    les des une est pour que qui dans par sur avec pas plus son ses aux du de la le un et ou en au ce cette ces
    sont mais comme tout tous elle ils nous vous leur leurs quoi quel quelle quels quelles comment quand
    est-ce faire fait peut doit avoir etre été être via the and for are what how
    """.split()
)


@dataclass(frozen=True)
class Passage:
    source: str  # ex. « knowledge/sujet.md › Rendu final »
    text: str
    # 1.23.0 (Context Manager) : fiabilité montrée à l'IA (« décision validée », « proposition non validée »…) et
    # priorité de sélection (0 : seulement si la question le demande, ex. l'historique ; 3 : décisions).
    reliability: str = ""
    priority: int = 1


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9_]{3,}", normalize(text))
    # Racine grossière (5 lettres) : « deadline » / « deadlines », « tester » / « tests ».
    return {w[:5] for w in words if w not in STOPWORDS}


def tracker_reliability(sheet: str, status: str) -> str:
    """Fiabilité d'une ligne du suivi, d'après son onglet et son statut (jamais devinée au-delà)."""
    value = " ".join((status or "").split()).upper()
    if sheet == "DECISIONS":
        return {"ACTIVE": "décision validée", "REMPLACÉE": "obsolète (décision remplacée)",
                "ANNULÉE": "obsolète (décision annulée)"}.get(value, "décision (état à vérifier)")
    if sheet == "OPEN_QUESTIONS":
        return {"RÉSOLUE": "question résolue", "ABANDONNÉE": "obsolète (question abandonnée)"}.get(value, "question ouverte")
    if sheet in HISTORY_SHEETS:
        return "historique des modifications"
    if value in ("VALIDÉ", "EN COURS", "TERMINÉ"):
        return f"validé par l'équipe ({value.lower()})"
    if value == "ABANDONNÉ":
        return "obsolète (abandonné)"
    if value:
        return f"proposition non validée ({value.lower()})"
    return "statut non renseigné"


def tracker_passages(rows: Iterable) -> list[Passage]:
    """Lignes du suivi importé (onglets du Google Sheet / classeur : FEATURES, DECISIONS…) en extraits : titre
    « Suivi › ONGLET › clé · titre », puis les colonnes renseignées. ``rows`` : vues du suivi (sheet, key, title,
    status, data). Depuis 1.23.0 : fiabilité d'après le statut, DASHBOARD ignoré, CHANGELOG en dernier recours."""
    passages = []
    for row in rows:
        if row.sheet in SKIPPED_SHEETS:
            continue
        fields = [f"{name} : {' '.join(str(value).split())}" for name, value in row.data.items()
                  if value not in (None, "") and str(value).strip()]
        if not fields:
            continue
        reliability = tracker_reliability(row.sheet, getattr(row, "status", ""))
        if row.sheet in HISTORY_SHEETS or reliability.startswith("obsolète"):
            priority = 0
        else:
            priority = SHEET_PRIORITY.get(row.sheet, 2)
        passages.append(Passage(f"Suivi › {row.sheet} › {row.key} · {row.title}"[:200], "\n".join(fields)[:CHUNK_CHARS],
                                reliability=reliability, priority=priority))
    return passages


def load_passages(
    *,
    planning: Planning | None = None,
    catalog: LinkCatalog | None = None,
    templates: Iterable[MessageTemplate] = (),
    knowledge_dir: Path = KNOWLEDGE_DIR,
    docs: Iterable[Path] = DOCS,
    memory_dir: Path | None = None,
    root: Path = PROJECT_ROOT,
) -> list[Passage]:
    passages: list[Passage] = []
    if knowledge_dir.is_dir():
        for path in sorted([*knowledge_dir.glob("*.md"), *knowledge_dir.glob("*.txt")]):
            if path.name.upper() != "README.MD":  # le mode d'emploi du dossier n'est pas une source
                passages.extend(_file_passages(path, root))
    if memory_dir is not None and memory_dir.is_dir():
        for path in sorted(memory_dir.glob("*.md")):
            if path.name.upper() != "README.MD":
                passages.extend(replace(p, reliability="mémoire du projet (statut indiqué dans le texte)", priority=2)
                                for p in _file_passages(path, root))
    if planning is not None:
        lines = [f"- {d.date:%d/%m/%Y} : {d.title}" + (f" ({d.details})" if d.details else "") for d in planning.deadlines]
        lines += [f"- étape : {s.title}" + (f" (responsable : {s.owner})" if s.owner else "") for s in planning.next_steps]
        if lines:
            passages.append(Passage("config/planning.toml › échéances et étapes", "\n".join(lines)))
    if catalog is not None:
        lines = [f"- {catalog.label(key)} : {url}" for key, url in catalog.urls.items() if url]
        missing = [catalog.label(key) for key in catalog.missing]
        if missing:
            lines.append("Liens pas encore renseignés : " + ", ".join(missing))
        if lines:
            passages.append(Passage("config/links.toml › liens du projet", "\n".join(lines)))
    for template in templates:
        body = "\n".join([template.description, *[f"{f.name}\n{f.value}" for f in template.fields]])
        passages.append(Passage(f"message permanent « {template.title} »", body.strip()))
    for path in docs:
        if path.is_file():
            passages.extend(_file_passages(path, root))
    return [p for p in passages if p.text.strip()]


def min_score(wanted: set[str]) -> int:
    """Score minimal d'un passage utile (1.22.0) : au moins 2 mots de la question (ou tous s'il n'y en a qu'un), et
    au moins le tiers des mots. Un seul mot commun ramenait des extraits sans rapport, que l'IA lisait ~2 min pour
    conclure qu'ils ne répondaient pas."""
    return min(len(wanted), max(2, -(-len(wanted) // 3)))


def scored(passages: list[Passage], question: str, *, strict: bool = True) -> list[tuple[int, Passage]]:
    """(score, extrait) des extraits assez pertinents, du plus pertinent au moins pertinent (ordre d'origine à
    égalité). Score : mots communs, un mot du titre compte double."""
    wanted = terms(question)
    if not wanted:
        return []
    needed = min_score(wanted) if strict else 1
    found = []
    for index, passage in enumerate(passages):
        score = len(wanted & terms(passage.text)) + 2 * len(wanted & terms(passage.source))
        if score >= needed:
            found.append((-score, index, passage))
    return [(-negative, p) for negative, _, p in sorted(found, key=lambda item: item[:2])]


def search(passages: list[Passage], question: str, limit: int = MAX_PASSAGES, *, strict: bool = True) -> list[Passage]:
    """Extraits classés par mots communs (un mot du titre compte double). ``strict`` : seuil de pertinence
    (``min_score``) ; False pour un petit corpus déjà ciblé (comptes rendus de réunion)."""
    return [p for _, p in scored(passages, question, strict=strict)[:limit]]


def _file_passages(path: Path, root: Path) -> list[Passage]:
    try:
        raw = path.read_bytes()[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
    except OSError:
        return []
    try:
        name = path.relative_to(root).as_posix()
    except ValueError:
        name = path.name
    passages = []
    for heading, body in _sections(raw):
        for i, chunk in enumerate(_chunks(body)):
            label = f"{name} › {heading}" if heading else name
            passages.append(Passage(label if i == 0 else f"{label} (suite)", chunk))
    return passages


def _sections(text: str) -> list[tuple[str, str]]:
    sections, heading, lines = [], "", []
    for line in text.splitlines():
        match = re.match(r"^#{1,4}\s+(.*)", line)
        if match:
            if any(l.strip() for l in lines):
                sections.append((heading, "\n".join(lines).strip()))
            heading, lines = match.group(1).strip(), []
        else:
            lines.append(line)
    if any(l.strip() for l in lines):
        sections.append((heading, "\n".join(lines).strip()))
    return sections


def _chunks(text: str) -> list[str]:
    chunks, current = [], ""
    for paragraph in re.split(r"\n\s*\n", text):
        if current and len(current) + len(paragraph) > CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}".strip() if current else paragraph[: CHUNK_CHARS * 2]
    if current:
        chunks.append(current)
    return chunks

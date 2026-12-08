"""Banc d'essai de l'IA locale (1.20.0) : protocole reproductible, voir docs/AI_LOCAL_BENCHMARK.md.

Deux sous-commandes, à lancer **à la main** (jamais par Samae) :

* ``python -m src.ai.bench exporter --db data/samae.sqlite3 --reunion 12 --sortie bench/r12.json``
  exporte la transcription d'une réunion en la **pseudonymisant** (orateurs → « Membre A », « Membre B »…,
  noms remplacés aussi dans le texte). Lecture seule de la base. La personne complète ensuite à la main la
  partie ``reference`` (décisions, actions, propositions, questions attendues).
* ``python -m src.ai.bench mesurer --modele samae-qwen --cas bench/*.json --sortie resultats.json``
  joue chaque cas contre le moteur local (127.0.0.1 seulement) et mesure : durée totale du compte rendu,
  tokens/s en lecture et en génération (API native d'Ollama), temps d'une question type /ia, mémoire du
  processus ollama (Linux, /proc), exactitude des citations (vérifiées par le code de Samae) et fidélité
  par rapport à la référence (rappel et éléments inventés).

Aucune donnée ne sort de la machine. Les mesures de qualité « fines » (français, pertinence du résumé)
restent une relecture humaine, notée dans le tableau de docs/AI_LOCAL_BENCHMARK.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from src.ai.local_provider import LocalProvider
from src.services.meeting_minutes import (
    EXTRACTION_SCHEMA,
    EXTRACTION_SYSTEM,
    EXTRACT_MAX_TOKENS,
    SECTIONS,
    Turn,
    Verification,
    chunk_turns,
    clean_text,
    merge_items,
    normalize,
    verify_items,
)

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
QUESTION_PROMPT = "Résume en trois phrases l'organisation d'une réunion de sprint pour une équipe de cinq étudiants."


# --- Export pseudonymisé ---------------------------------------------------------------------------


def pseudonymize(segments: list[dict], extra_names: list[str] = ()) -> tuple[list[dict], dict[str, str]]:
    """Remplace chaque orateur par « Membre A », « Membre B »… et ses noms dans le texte. Renvoie (segments, table)."""
    table: dict[str, str] = {}
    for seg in segments:
        name = seg["speaker"]
        if name not in table:
            table[name] = f"Membre {chr(ord('A') + len(table))}" if len(table) < 26 else f"Membre {len(table) + 1}"
    for name in extra_names:
        if name and name not in table:
            table[name] = f"Personne {len(table) + 1}"
    patterns = [(re.compile(rf"(?i)(?<!\w){re.escape(n)}(?!\w)"), alias) for n, alias in
                sorted(table.items(), key=lambda kv: -len(kv[0])) if len(n) >= 2]
    out = []
    for seg in segments:
        text = seg["text"]
        for pattern, alias in patterns:
            text = pattern.sub(alias, text)
        out.append({"time": seg["time"], "speaker": table[seg["speaker"]], "text": text})
    return out, table


def export_meeting(db_path: Path, meeting_id: int) -> dict:
    """Cas de test à partir d'une réunion réelle : transcription pseudonymisée, référence à compléter à la main."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)  # lecture seule
    conn.row_factory = sqlite3.Row
    try:
        meeting = conn.execute("SELECT id, title FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        if meeting is None:
            raise SystemExit(f"Réunion #{meeting_id} introuvable.")
        rows = conn.execute(
            """
            SELECT s.started_at, s.speaker_name, s.text FROM meeting_transcript_segments s
              JOIN meeting_recordings r ON r.id = s.recording_id
             WHERE r.meeting_id = ? AND r.transcript_deleted_at IS NULL
             ORDER BY s.started_at, s.recording_id, s.seq
            """,
            (meeting_id,),
        ).fetchall()
        participants = [r["user_name"] for r in conn.execute(
            "SELECT user_name FROM meeting_participants WHERE meeting_id = ?", (meeting_id,))]
    finally:
        conn.close()
    segments = [{"time": r["started_at"][11:19], "speaker": r["speaker_name"], "text": r["text"]} for r in rows]
    anonymized, _ = pseudonymize(segments, participants)
    return {
        "id": f"reunion-{meeting_id}",
        "titre": "Réunion pseudonymisée (titre retiré)",
        "segments": anonymized,
        "reference": {"decisions": [], "actions": [], "propositions": [], "questions": []},
        "note": "Complétez « reference » à la main AVANT de lancer le banc (voir docs/AI_LOCAL_BENCHMARK.md).",
    }


# --- Mesures --------------------------------------------------------------------------------------


def case_turns(case: dict) -> list[Turn]:
    turns: list[Turn] = []
    for seg in case["segments"]:
        text = clean_text(seg["text"])
        if text:
            turns.append(Turn(len(turns), seg["time"], seg["speaker"], text.replace("<", "‹").replace(">", "›")))
    return turns


def _overlap(a: str, b: str) -> float:
    wa, wb = set(normalize(a).split()), set(normalize(b).split())
    return len(wa & wb) / max(1, min(len(wa), len(wb)))


def score_against_reference(merged: dict, reference: dict, threshold: float = 0.5) -> dict:
    """Rappel par catégorie (élément de référence retrouvé) et éléments « inventés » (sans équivalent attendu)."""
    pairs = {"decisions": "decisions_a_confirmer", "actions": "actions", "propositions": "propositions", "questions": "questions"}
    result = {}
    for ref_key, section in pairs.items():
        expected = [e if isinstance(e, str) else e.get("texte", "") for e in reference.get(ref_key, [])]
        found = [f"{i.text} {i.quote}" for i in merged.get(section, [])]
        hits = sum(1 for e in expected if any(_overlap(e, f) >= threshold for f in found))
        extra = sum(1 for f in found if not any(_overlap(e, f) >= threshold for e in expected))
        result[ref_key] = {"attendus": len(expected), "retrouves": hits, "en_trop": extra}
    owners = [a for a in reference.get("actions", []) if isinstance(a, dict)]
    result["responsables_inventes"] = sum(
        1 for i in merged.get("actions", []) if i.owner not in (None, "non précisé")
        and not any(normalize(i.owner) == normalize(a.get("responsable", "")) for a in owners)
    )
    return result


def ollama_rss_mb() -> float | None:
    """Mémoire résidente des processus « ollama » (Linux) ; None si introuvable."""
    total, found = 0, False
    for status in Path("/proc").glob("[0-9]*/status"):
        try:
            text = status.read_text()
        except OSError:
            continue
        if re.search(r"^Name:\s*ollama", text, re.M):
            match = re.search(r"^VmRSS:\s*(\d+) kB", text, re.M)
            if match:
                total += int(match.group(1))
                found = True
    return round(total / 1024, 1) if found else None


def load_avg() -> float | None:
    try:
        return os.getloadavg()[0]
    except (OSError, AttributeError):
        return None


async def native_speed(base_url: str, model: str, timeout: float, think: bool = False) -> dict:
    """Tokens/s en lecture (prompt_eval) et en génération (eval) via l'API native d'Ollama (/api/generate)."""
    import aiohttp

    root = base_url.rsplit("/v1", 1)[0]
    payload = {"model": model, "prompt": QUESTION_PROMPT, "stream": False, "options": {"temperature": 0}}
    if not think:
        payload["think"] = False  # comme AI_LOCAL_THINK=false dans Samae
    async with aiohttp.ClientSession(trust_env=False) as session:
        async with session.post(f"{root}/api/generate", json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            data = await resp.json()
    def rate(count: str, duration: str) -> float | None:
        if not data.get(count) or not data.get(duration):
            return None
        return round(data[count] / (data[duration] / 1e9), 2)
    return {"lecture_tokens_s": rate("prompt_eval_count", "prompt_eval_duration"),
            "generation_tokens_s": rate("eval_count", "eval_duration"),
            "duree_totale_s": round(data.get("total_duration", 0) / 1e9, 1)}


async def run_case(provider: LocalProvider, case: dict, chunk_chars: int) -> dict:
    turns = case_turns(case)
    verification = Verification()
    started = time.monotonic()
    failed = 0
    peak = ollama_rss_mb()
    for chunk in chunk_turns(turns, chunk_chars):
        prompt = ("<reunion>\nTitre : " + case.get("titre", "?") + "\n</reunion>\n\n<transcription>\n"
                  + "\n".join(t.line() for t in chunk) + "\n</transcription>")
        try:
            raw, _ = await provider.complete_json(EXTRACTION_SYSTEM, prompt, schema=EXTRACTION_SCHEMA,
                                                  max_tokens=EXTRACT_MAX_TOKENS)
        except Exception as exc:  # banc : on note l'échec et on continue
            failed += 1
            print(f"  morceau en échec : {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        verify_items(raw, chunk, verification)
        rss = ollama_rss_mb()
        peak = max(p for p in (peak, rss) if p is not None) if (peak or rss) else None
    elapsed = time.monotonic() - started
    merged = merge_items(verification.kept)
    proposed = len(verification.kept) + sum(verification.rejected.values())
    return {
        "cas": case.get("id"), "tours": len(turns), "morceaux_en_echec": failed,
        "duree_compte_rendu_s": round(elapsed, 1), "ram_ollama_pic_mo": peak, "charge_1min": load_avg(),
        "citations_proposees": proposed, "citations_verifiees": len(verification.kept),
        "exactitude_citations": round(len(verification.kept) / proposed, 3) if proposed else None,
        "rejets": verification.rejected, "retrogradations": verification.downgraded,
        "fidelite": score_against_reference(merged, case.get("reference", {})),
        "elements": {k: [i.text for i in merged[k]] for k in SECTIONS},
    }


async def measure(args: argparse.Namespace) -> dict:
    host = (urlsplit(args.url).hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise SystemExit("Le banc ne parle qu'à un moteur local (127.0.0.1) : aucune donnée ne doit sortir de la machine.")
    provider = LocalProvider(args.modele, base_url=args.url, timeout=args.timeout, max_prompt_chars=200_000,
                             think=getattr(args, "reflexion", False))
    report: dict = {"modele": args.modele, "ram_ollama_repos_mo": ollama_rss_mb(), "date": time.strftime("%Y-%m-%d %H:%M")}
    try:
        report["vitesse"] = await native_speed(args.url, args.modele, args.timeout, think=getattr(args, "reflexion", False))
        started = time.monotonic()
        await provider.complete("Réponds en français, brièvement.", QUESTION_PROMPT, max_tokens=400)
        report["temps_question_ia_s"] = round(time.monotonic() - started, 1)
        report["cas"] = []
        for path in args.cas:
            case = json.loads(Path(path).read_text(encoding="utf-8"))
            print(f"Cas {case.get('id', path)}…", file=sys.stderr)
            report["cas"].append(await run_case(provider, case, args.morceau))
    finally:
        await provider.close()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.ai.bench", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="commande", required=True)
    exp = sub.add_parser("exporter", help="exporte une réunion réelle en cas de test pseudonymisé")
    exp.add_argument("--db", required=True, type=Path)
    exp.add_argument("--reunion", required=True, type=int)
    exp.add_argument("--sortie", required=True, type=Path)
    mes = sub.add_parser("mesurer", help="joue les cas de test contre un modèle local")
    mes.add_argument("--modele", required=True)
    mes.add_argument("--url", default="http://127.0.0.1:11434/v1")
    mes.add_argument("--cas", nargs="+", required=True)
    mes.add_argument("--morceau", type=int, default=9_000, help="taille des morceaux (caractères)")
    mes.add_argument("--timeout", type=float, default=1800.0)
    mes.add_argument("--sortie", type=Path)
    mes.add_argument("--reflexion", action="store_true", help="laisse le modèle « réfléchir » (AI_LOCAL_THINK=true)")
    args = parser.parse_args(argv)
    if args.commande == "exporter":
        case = export_meeting(args.db, args.reunion)
        args.sortie.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{len(case['segments'])} segment(s) exporté(s) dans {args.sortie} : complétez « reference » à la main.")
        return 0
    report = asyncio.run(measure(args))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.sortie:
        args.sortie.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

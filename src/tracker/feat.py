"""Gérer les FEAT-xxx (et les autres lignes) du classeur local, **sans Internet ni Discord**.

    python -m src.tracker.feat liste [--onglet FEATURES] [--statut "VALIDÉ"]
    python -m src.tracker.feat voir FEAT-002
    python -m src.tracker.feat ajouter --nom "Double saut" --categorie Gameplay [--description …] [--statut PROPOSÉ]
    python -m src.tracker.feat statut FEAT-002 "EN COURS"
    python -m src.tracker.feat modifier FEAT-002 --champ "Notes complémentaires" --valeur "…"

Le classeur est ``--classeur`` ou, à défaut, ``TRACKER_WORKBOOK_PATH`` du fichier ``.env``. Toute écriture
montre d'abord ce qui va changer et demande confirmation (``--oui`` pour s'en passer) ; elle échoue
proprement si le fichier est ouvert dans Excel, absent, ou modifié pendant l'opération, et une
sauvegarde de la version précédente est gardée. Le CHANGELOG du classeur est complété.

Codes de sortie : 0 réussi, 1 refusé ou annulé, 2 classeur inaccessible.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

from src.tracker.checks import sheets_from_xlsx
from src.tracker.feat_store import FeatError, Planner
from src.tracker.local_file import LocalWorkbook, WorkbookFileError
from src.tracker.xlsx_patch import PatchError, patch_workbook


def _workbook_path(value: str | None) -> Path | None:
    if value:
        return Path(value)
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:  # pragma: no cover
        pass
    raw = os.environ.get("TRACKER_WORKBOOK_PATH", "").strip()
    return Path(raw) if raw else None


def _print_row(row: dict[str, str]) -> None:
    for header, value in row.items():
        if value:
            print(f"  {header} : {value}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Lignes du classeur de suivi, en local (FEAT-xxx, GP-xxx…).")
    parser.add_argument("--classeur", help="chemin du .xlsx (sinon TRACKER_WORKBOOK_PATH)")
    parser.add_argument("--oui", action="store_true", help="écrire sans demander de confirmation")
    parser.add_argument("--auteur", default=os.environ.get("USERNAME") or os.environ.get("USER") or "inconnu")
    sub = parser.add_subparsers(dest="action", required=True)
    liste = sub.add_parser("liste")
    liste.add_argument("--onglet", default="FEATURES")
    liste.add_argument("--statut")
    voir = sub.add_parser("voir")
    voir.add_argument("cle")
    ajouter = sub.add_parser("ajouter")
    ajouter.add_argument("--onglet", default="FEATURES")
    ajouter.add_argument("--nom", required=True)
    ajouter.add_argument("--categorie", default="")
    ajouter.add_argument("--description", default="")
    ajouter.add_argument("--statut", default="PROPOSÉ")
    ajouter.add_argument("--priorite", default="")
    ajouter.add_argument("--source", default="")
    statut = sub.add_parser("statut")
    statut.add_argument("cle")
    statut.add_argument("valeur")
    modifier = sub.add_parser("modifier")
    modifier.add_argument("cle")
    modifier.add_argument("--champ", required=True)
    modifier.add_argument("--valeur", required=True)
    return parser


ADD_FIELDS = {
    "FEATURES": {"nom": "Nom de la fonctionnalité", "categorie": "Catégorie", "description": "Description détaillée",
                 "statut": "Statut", "priorite": "Priorité", "source": "Source (provenance)"},
    "IDEAS": {"nom": "Nom de l'idée", "categorie": "Catégorie", "description": "Description", "statut": "Statut"},
    "GAMEPLAY": {"nom": "Nom", "categorie": "Domaine", "description": "Description / règle", "statut": "Statut",
                 "source": "Source (provenance)"},
    "ART_DIRECTION": {"nom": "Nom", "categorie": "Type", "description": "Description", "statut": "Statut",
                      "source": "Source (provenance)"},
    "UI_UX": {"nom": "Nom", "categorie": "Type d'élément", "description": "Description", "statut": "Statut",
              "source": "Source (provenance)"},
}


def main(argv: list[str] | None = None, *, confirm=input) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    path = _workbook_path(args.classeur)
    if path is None:
        print("Indiquez le classeur : --classeur <fichier.xlsx> ou TRACKER_WORKBOOK_PATH dans .env.", file=sys.stderr)
        return 2
    workbook = LocalWorkbook(path)
    try:
        snapshot = workbook.read()
        planner = Planner(sheets_from_xlsx(snapshot.data), today=dt.date.today())
    except WorkbookFileError as exc:
        print(exc, file=sys.stderr)
        return 2
    origin = f"Samae, ligne de commande ({args.auteur})"
    try:
        if args.action == "liste":
            rows = planner.rows(args.onglet)
            spec_status = next((h for h in (rows[0] if rows else {}) if h in ("Statut", "État de la décision")), None)
            for row in rows:
                if args.statut and spec_status and row.get(spec_status, "").casefold() != args.statut.casefold():
                    continue
                name = next((v for k, v in row.items() if k.startswith("Nom") or k in ("Question", "Sujet")), "")
                print(f"{row.get('ID', '?'):10} {row.get(spec_status, '') if spec_status else '':14} {name}")
            return 0
        if args.action == "voir":
            sheet = planner.find_sheet(args.cle)
            print(f"{sheet} · {args.cle}")
            _print_row(planner.get(sheet, args.cle))
            return 0
        if args.action == "ajouter":
            fields = ADD_FIELDS.get(args.onglet)
            if fields is None:
                raise FeatError(f"Ajout non prévu dans {args.onglet} depuis la ligne de commande.")
            values = {fields[k]: getattr(args, k) for k in fields if getattr(args, k)}
            planner.add(args.onglet, values, origin=origin)
        elif args.action == "statut":
            sheet = planner.find_sheet(args.cle)
            status = "État de la décision" if sheet == "DECISIONS" else "Statut"
            if not planner.update(sheet, args.cle, {status: args.valeur}, origin=origin):
                print("Rien à changer : la valeur est déjà celle-ci.")
                return 0
        else:
            sheet = planner.find_sheet(args.cle)
            if not planner.update(sheet, args.cle, {args.champ: args.valeur}, origin=origin):
                print("Rien à changer : la valeur est déjà celle-ci.")
                return 0
    except FeatError as exc:
        print(f"Refusé : {exc}", file=sys.stderr)
        return 1
    print("Modifications prévues :")
    for line in planner.summary:
        print(f"  - {line}")
    print(f"  (+ {sum(len(c) for c in planner.edits.values())} cellule(s), CHANGELOG compris, dans {path.name})")
    if not args.oui and confirm("Écrire dans le classeur ? [o/N] ").strip().lower() not in ("o", "oui", "y", "yes"):
        print("Annulé : rien n'a été écrit.")
        return 1
    try:
        data = patch_workbook(snapshot.data, planner.edits)
        saved = workbook.write(data, expected_sha256=snapshot.sha256, reason="avant-feat")
    except (WorkbookFileError, PatchError) as exc:
        print(f"Rien n'a été écrit : {exc}", file=sys.stderr)
        return 2
    print(f"Classeur mis à jour. Version précédente sauvegardée : {saved}")
    print("Les compteurs du DASHBOARD se recalculent à la prochaine ouverture dans Excel ou LibreOffice.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

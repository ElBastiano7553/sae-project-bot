"""Lecture, création et mise à jour des lignes du classeur (FEAT-xxx, GP-xxx…), directement dans le fichier.

``Planner`` part des valeurs affichées du classeur (``checks.sheets_from_xlsx``) et prépare les
cellules à écrire (``xlsx_patch.patch_workbook``) :

* ``update`` : nouvelles valeurs pour une ligne existante (repérée par son identifiant) ;
* ``add`` : nouvelle ligne à la suite des autres, avec le prochain identifiant libre (FEAT-012…) ;
* chaque opération ajoute sa ligne au CHANGELOG (date, type, élément, ancienne et nouvelle information,
  origine), comme le fait l'équipe à la main.

Les listes (statut, catégorie, priorité…) sont contrôlées avec celles du classeur (``checks.SPECS``) :
une valeur hors liste est refusée, une variante d'écriture (« en cours ») est corrigée (« EN COURS »).
Rien n'est écrit ici : l'écriture passe par ``local_file.LocalWorkbook`` (verrou, conflit, sauvegarde).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from src.tracker.checks import SPEC_BY_NAME, Sheets, _same, _table, column_letter, parse_date

CHANGELOG = "CHANGELOG"
CHANGELOG_COLUMNS = {
    "date": "Date",
    "type": "Type de modification",
    "item": "Élément concerné",
    "old": "Ancienne information",
    "new": "Nouvelle information",
    "origin": "Origine de la modification",
}
TEXT_MAX = 2000


class FeatError(Exception):
    """Opération refusée : message en français."""


@dataclass
class Planner:
    sheets: Sheets
    today: dt.date = field(default_factory=dt.date.today)
    edits: dict[str, dict[str, object]] = field(default_factory=dict)
    summary: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._tables = {name: _table(name, rows) for name, rows in self.sheets.items()}
        self._next_row: dict[str, int] = {}
        for table in self._tables.values():
            if table.spec is None or table.header_row is None:
                continue
            id_header = table.header(table.spec.id_column)
            for row in table.rows:
                key = row.get(id_header)
                if key:
                    table.by_id.setdefault(key, row)

    # --- Lecture ---------------------------------------------------------------------------------

    def table(self, sheet: str):
        table = self._tables.get(sheet)
        if table is None or table.header_row is None:
            raise FeatError(f"Onglet {sheet} absent du classeur (ou sans ligne d'en-tête).")
        return table

    def rows(self, sheet: str = "FEATURES") -> list[dict[str, str]]:
        return [dict(r.values) for r in self.table(sheet).rows]

    def get(self, sheet: str, key: str) -> dict[str, str]:
        row = self.table(sheet).by_id.get(key)
        if row is None:
            raise FeatError(f"{key} introuvable dans {sheet}.")
        return dict(row.values)

    def find_sheet(self, key: str) -> str:
        prefix = key.split("-", 1)[0]
        for name, spec in SPEC_BY_NAME.items():
            if spec.prefix == prefix:
                return name
        for name, table in self._tables.items():
            if key in table.by_id:
                return name
        raise FeatError(f"Aucun onglet ne correspond à l'identifiant {key}.")

    # --- Préparation des écritures -----------------------------------------------------------------

    def _canonical(self, sheet: str, header: str, value: object) -> object:
        spec = SPEC_BY_NAME.get(sheet)
        if isinstance(value, str):
            value = " ".join(value.split()) if "\n" not in value else value.strip()
            if len(value) > TEXT_MAX:
                raise FeatError(f"« {header} » est trop long ({len(value)} caractères, maximum {TEXT_MAX}).")
            iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?", value)
            if iso and spec and any(_same(header, d) for d in spec.dates):
                value = f"{iso.group(3)}/{iso.group(2)}/{iso.group(1)}"
        if spec is not None and isinstance(value, str) and value:
            allowed = next((v for k, v in spec.lists.items() if _same(k, header)), None)
            if allowed is not None:
                exact = next((a for a in allowed if _same(a, value)), None)
                if exact is None:
                    raise FeatError(f"« {value} » n'est pas une valeur possible pour « {header} » ({', '.join(allowed)}).")
                value = exact
            if spec and any(_same(header, d) for d in spec.dates) and parse_date(str(value)) is None:
                raise FeatError(f"« {header} » doit être une date JJ/MM/AAAA (reçu « {value} »).")
        return value

    def _cell(self, sheet: str, ref: str, value: object) -> None:
        self.edits.setdefault(sheet, {})[ref] = value

    def _row_number(self, sheet: str) -> int:
        table = self.table(sheet)
        if sheet not in self._next_row:
            last = max([table.header_row] + [r.number for r in table.rows])
            self._next_row[sheet] = last + 1
        number = self._next_row[sheet]
        self._next_row[sheet] += 1
        return number

    def _letters(self, sheet: str) -> dict[str, str]:
        table = self.table(sheet)
        header_cells = self.sheets[sheet][table.header_row - 1]
        return {h: column_letter(i) for i, h in enumerate(header_cells) if h}

    def next_key(self, sheet: str) -> str:
        spec = SPEC_BY_NAME.get(sheet)
        table = self.table(sheet)
        prefix = spec.prefix if spec and spec.prefix else None
        numbers = []
        for key in table.by_id:
            match = re.fullmatch(r"([A-Z]{1,6})-(\d{3,4})", key)
            if match and (prefix is None or match.group(1) == prefix):
                prefix = prefix or match.group(1)
                numbers.append(int(match.group(2)))
        if prefix is None:
            raise FeatError(f"Impossible de deviner le préfixe des identifiants de {sheet}.")
        return f"{prefix}-{max(numbers, default=0) + 1:03d}"

    def update(self, sheet: str, key: str, values: Mapping[str, object], *, origin: str) -> list[str]:
        """Prépare la mise à jour de ``key`` ; renvoie les colonnes réellement modifiées."""
        table = self.table(sheet)
        row = table.by_id.get(key)
        if row is None:
            raise FeatError(f"{key} introuvable dans {sheet}.")
        id_header = table.header(table.spec.id_column) if table.spec else None
        changed: list[str] = []
        old_parts, new_parts = [], []
        for wanted, value in values.items():
            header = table.header(wanted)
            if header is None:
                raise FeatError(f"Colonne « {wanted} » introuvable dans {sheet}.")
            if header == id_header:
                raise FeatError("L'identifiant d'une ligne ne se modifie pas.")
            value = self._canonical(sheet, header, value)
            before = row.get(header)
            if str(value or "") == before:
                continue
            self._cell(sheet, row.cell(header), value)
            row.values[header] = str(value or "")
            changed.append(header)
            old_parts.append(f"{header} : {before or 'vide'}")
            new_parts.append(f"{header} : {value or 'vide'}")
        if changed:
            self._changelog("Modification", f"{sheet} : {key} ({', '.join(changed)})", " ; ".join(old_parts), " ; ".join(new_parts), origin)
            self.summary.append(f"{key} : " + " ; ".join(new_parts))
        return changed

    def add(self, sheet: str, values: Mapping[str, object], *, origin: str, key: str | None = None, strict: bool = True) -> str:
        """Prépare une nouvelle ligne ; renvoie son identifiant.

        ``strict`` : refuser une ligne dont un champ obligatoire est vide. Une proposition déjà validée par un
        admin sur Discord est écrite même incomplète (``/suivi action:verifier`` le signalera ensuite).
        """
        table = self.table(sheet)
        spec = table.spec
        key = key or self.next_key(sheet)
        if key in table.by_id:
            raise FeatError(f"{key} existe déjà dans {sheet}.")
        letters = self._letters(sheet)
        record: dict[str, object] = {}
        for wanted, value in values.items():
            header = table.header(wanted)
            if header is None:
                raise FeatError(f"Colonne « {wanted} » introuvable dans {sheet}.")
            record[header] = self._canonical(sheet, header, value)
        id_header = table.header(spec.id_column) if spec else None
        if id_header:
            record[id_header] = key
        if spec and spec.added_date and table.header(spec.added_date) and not record.get(table.header(spec.added_date)):
            record[table.header(spec.added_date)] = self.today.strftime("%d/%m/%Y")
        missing = [c for c in (spec.required if spec else ()) if table.header(c) and not record.get(table.header(c))]
        if missing and strict:
            raise FeatError(f"À remplir pour ajouter une ligne dans {sheet} : {', '.join(missing)}.")
        number = self._row_number(sheet)
        for header, value in record.items():
            if value not in (None, ""):
                self._cell(sheet, f"{letters[header]}{number}", value)
        title = table.header(spec.title_column) if spec else None
        table.by_id[key] = None  # réservé pour les ajouts suivants de la même série
        self._changelog("Ajout", f"{sheet} : {key}", "Aucune", f"{record.get(title, '') if title else ''}".strip() or key, origin)
        self.summary.append(f"{key} ajouté dans {sheet} (ligne {number})")
        return key

    def _changelog(self, kind: str, item: str, old: str, new: str, origin: str) -> None:
        if CHANGELOG not in self._tables or self._tables[CHANGELOG].header_row is None:
            return
        table = self._tables[CHANGELOG]
        letters = self._letters(CHANGELOG)
        values = {"date": self.today.strftime("%d/%m/%Y"), "type": kind, "item": item, "old": old, "new": new, "origin": origin}
        number = self._row_number(CHANGELOG)
        for slot, wanted in CHANGELOG_COLUMNS.items():
            header = table.header(wanted)
            if header is not None:
                self._cell(CHANGELOG, f"{letters[header]}{number}", values[slot][:TEXT_MAX])

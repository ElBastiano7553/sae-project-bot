"""Modification ciblée de cellules dans un .xlsx, sans toucher au reste du fichier.

openpyxl réécrit tout le classeur et perd les graphiques (le DASHBOARD du classeur de l'équipe en
contient un). Ici, seules les cellules demandées sont remplacées dans le XML de leur onglet ; toutes
les autres parties du fichier (graphiques, styles, listes déroulantes, formules, tableaux, filtres)
sont recopiées **octet pour octet**.

* une cellule garde son style (attribut ``s``) ; une cellule créée prend le style de la cellule du
  dessus dans la même colonne ;
* le texte est écrit en « chaîne en ligne » (``t="inlineStr"``) : la table des chaînes partagées n'est
  pas modifiée ;
* une cellule qui contient une formule n'est **jamais** remplacée (``FormulaCell``) ;
* le classeur est marqué « à recalculer à l'ouverture » pour que les compteurs du DASHBOARD se mettent
  à jour dans Excel ou Google Sheets.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections.abc import Mapping
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"

_ROW = re.compile(r"<row\b[^>]*?\br=\"(\d+)\"[^>]*?(?:/>|>.*?</row>)", re.S)
_CELL = re.compile(r"<c\b[^>]*?\br=\"([A-Z]{1,3})(\d+)\"[^>]*?(?:/>|>.*?</c>)", re.S)
_STYLE = re.compile(r"\bs=\"(\d+)\"")
_ROW_OPEN = re.compile(r"<row\b[^>]*?(/?)>", re.S)

Edits = Mapping[str, Mapping[str, object]]  # onglet → {"I4": "EN COURS", …}


class PatchError(Exception):
    """Le classeur ne peut pas être modifié sans risque (structure inattendue)."""


class FormulaCell(PatchError):
    """Cellule à formule : Samae n'écrit jamais à la place d'une formule."""


def column_index(letters: str) -> int:
    value = 0
    for ch in letters:
        value = value * 26 + (ord(ch) - 64)
    return value


def column_letter(index: int) -> str:
    """1 → A, 27 → AA."""
    letters = ""
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def split_ref(ref: str) -> tuple[str, int]:
    match = re.fullmatch(r"([A-Z]{1,3})(\d+)", ref)
    if match is None:
        raise PatchError(f"Référence de cellule invalide : {ref!r}.")
    return match.group(1), int(match.group(2))


def sheet_paths(zf: zipfile.ZipFile) -> dict[str, str]:
    """Nom d'onglet → chemin de son XML dans l'archive (``xl/worksheets/sheet2.xml``)."""
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    targets = {r.get("Id"): r.get("Target") for r in rels.iter(f"{{{NS_PKG}}}Relationship")}
    result: dict[str, str] = {}
    for sheet in workbook.iter(f"{{{NS_MAIN}}}sheet"):
        target = targets.get(sheet.get(f"{{{NS_REL}}}id"))
        if not target:
            continue
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        result[sheet.get("name")] = path
    return result


def _cell_xml(ref: str, value: object, style: str | None) -> str:
    s = f' s="{style}"' if style is not None else ""
    if value is None or value == "":
        return f'<c r="{ref}"{s}/>'
    if isinstance(value, bool):
        return f'<c r="{ref}"{s} t="b"><v>{int(value)}</v></c>'
    if isinstance(value, int | float):
        return f'<c r="{ref}"{s}><v>{value}</v></c>'
    text = str(value)
    space = ' xml:space="preserve"' if text != text.strip() or "\n" in text else ""
    return f'<c r="{ref}"{s} t="inlineStr"><is><t{space}>{escape(text)}</t></is></c>'


def _row_cells(row_xml: str) -> list[tuple[str, int, str]]:
    """[(lettres, ligne, xml)] des cellules d'une ligne, dans l'ordre du fichier."""
    return [(m.group(1), int(m.group(2)), m.group(0)) for m in _CELL.finditer(row_xml)]


def _styles_by_column(rows: dict[int, str]) -> dict[int, dict[str, str]]:
    result: dict[int, dict[str, str]] = {}
    for number, xml in rows.items():
        styles = {}
        for letters, _n, cell in _row_cells(xml):
            match = _STYLE.search(cell.split(">", 1)[0])
            if match:
                styles[letters] = match.group(1)
        result[number] = styles
    return result


def _patch_row(row_xml: str, number: int, edits: dict[str, object], above_styles: dict[str, str]) -> str:
    opening = _ROW_OPEN.match(row_xml)
    if opening is None:
        raise PatchError(f"Ligne {number} illisible.")
    head = row_xml[: opening.end()]
    if opening.group(1):  # <row …/> : ligne vide
        head = head[:-2] + ">"
        body = ""
    else:
        body = row_xml[opening.end(): -len("</row>")]
    cells = _row_cells(body)
    remaining = dict(edits)
    out: list[str] = []
    for letters, _n, cell in cells:
        if letters in remaining:
            if "<f>" in cell or "<f " in cell:
                raise FormulaCell(f"La cellule {letters}{number} contient une formule.")
            style = _STYLE.search(cell.split(">", 1)[0])
            new_cells = sorted((k for k in remaining if column_index(k) < column_index(letters)), key=column_index)
            for k in new_cells:
                out.append(_cell_xml(f"{k}{number}", remaining.pop(k), above_styles.get(k)))
            out.append(_cell_xml(f"{letters}{number}", remaining.pop(letters), style.group(1) if style else None))
        else:
            new_cells = sorted((k for k in remaining if column_index(k) < column_index(letters)), key=column_index)
            for k in new_cells:
                out.append(_cell_xml(f"{k}{number}", remaining.pop(k), above_styles.get(k)))
            out.append(cell)
    for k in sorted(remaining, key=column_index):
        out.append(_cell_xml(f"{k}{number}", remaining[k], above_styles.get(k)))
    # Les « spans » (plage de colonnes indicative) peuvent devenir faux : on les retire, Excel les recalcule.
    head = re.sub(r'\sspans="[^"]*"', "", head)
    return head + "".join(out) + "</row>"


def patch_sheet_xml(xml: str, edits: Mapping[str, object]) -> str:
    """Applique ``edits`` ({"I4": valeur}) au XML d'un onglet."""
    by_row: dict[int, dict[str, object]] = {}
    for ref, value in edits.items():
        letters, number = split_ref(ref)
        by_row.setdefault(number, {})[letters] = value
    if "<sheetData/>" in xml:
        xml = xml.replace("<sheetData/>", "<sheetData></sheetData>", 1)
    start = xml.find("<sheetData>")
    end = xml.find("</sheetData>")
    if start < 0 or end < 0:
        raise PatchError("Onglet sans zone de données (sheetData).")
    data = xml[start + len("<sheetData>"): end]
    rows = {int(m.group(1)): m.group(0) for m in _ROW.finditer(data)}
    styles = _styles_by_column(rows)
    new_rows = dict(rows)
    for number, cells in sorted(by_row.items()):
        above = next((styles[n] for n in sorted(styles, reverse=True) if n < number and styles[n]), {})
        current = rows.get(number, f'<row r="{number}"/>')
        new_rows[number] = _patch_row(current, number, cells, above)
    body = "".join(new_rows[n] for n in sorted(new_rows))
    xml = xml[: start + len("<sheetData>")] + body + xml[end:]
    last_row = max(new_rows, default=1)
    last_col = max((column_index(split_ref(r)[0]) for r in edits), default=1)

    def widen(match: re.Match) -> str:
        first, _, second = match.group(1).partition(":")
        letters, number = split_ref(second or first)
        return f'<dimension ref="{first}:{column_letter(max(column_index(letters), last_col))}{max(number, last_row)}"/>'

    return re.sub(r'<dimension ref="([A-Z]+\d+(?::[A-Z]+\d+)?)"\s*/>', widen, xml, count=1)


def _full_calc(workbook_xml: str) -> str:
    if "<calcPr" in workbook_xml:
        if "fullCalcOnLoad" in workbook_xml:
            return re.sub(r'fullCalcOnLoad="[^"]*"', 'fullCalcOnLoad="1"', workbook_xml, count=1)
        return workbook_xml.replace("<calcPr", '<calcPr fullCalcOnLoad="1"', 1)
    for anchor in ("</definedNames>", "</sheets>"):
        if anchor in workbook_xml:
            return workbook_xml.replace(anchor, anchor + '<calcPr fullCalcOnLoad="1"/>', 1)
    return workbook_xml


def patch_workbook(data: bytes, edits: Edits) -> bytes:
    """Nouveau contenu du classeur avec les cellules modifiées ; tout le reste est recopié tel quel."""
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PatchError("Ce fichier n'est pas un classeur .xlsx valide.") from exc
    with source:
        paths = sheet_paths(source)
        missing = [name for name in edits if name not in paths]
        if missing:
            raise PatchError(f"Onglet(s) absent(s) du classeur : {', '.join(missing)}.")
        replaced: dict[str, bytes] = {}
        for name, cells in edits.items():
            if cells:
                xml = source.read(paths[name]).decode("utf-8")
                replaced[paths[name]] = patch_sheet_xml(xml, cells).encode("utf-8")
        if replaced:
            replaced["xl/workbook.xml"] = _full_calc(source.read("xl/workbook.xml").decode("utf-8")).encode("utf-8")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as target:
            for item in source.infolist():
                content = replaced.get(item.filename)
                if content is None:
                    target.writestr(item, source.read(item.filename))
                else:
                    info = zipfile.ZipInfo(item.filename, date_time=item.date_time)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = item.external_attr
                    target.writestr(info, content)
    return out.getvalue()

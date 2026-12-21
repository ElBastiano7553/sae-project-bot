"""Classeur fictif à la structure du classeur LUNASTEH (mêmes onglets et en-têtes, données inventées)."""

from __future__ import annotations

import io

from openpyxl import Workbook

DEC_HEADERS = ["ID", "Sujet", "Décision prise", "Justification", "Date", "Alternatives envisagées",
               "Fonctionnalités concernées", "État de la décision", "Remplace (ID décision)", "Source (provenance)"]


def lunasteh_like(*, weapon: str = "L'arme est une lance évolutive.", extra_question: bool = False) -> bytes:
    wb = Workbook()
    dash = wb.active
    dash.title = "DASHBOARD"
    dash["A1"] = "Tableau de bord"
    ideas = wb.create_sheet("IDEAS")
    ideas.append(["ID", "Idée", "Description", "Auteur", "Date", "Statut", "Source"])
    ideas.append(["IDEA-001", "Mode photo", "Figer le jeu pour une capture", "Alice", "2026-10-01", "PROPOSÉ", ""])
    decisions = wb.create_sheet("DECISIONS")
    decisions.append(DEC_HEADERS)
    decisions.append(["DEC-001", "Moteur", "Le jeu utilise Pygame.", "Choix technique", "2026-10-01", "", "", "ACTIVE", "", "Essai"])
    decisions.append(["DEC-002", "Arme du joueur", weapon, "Choix de test", "2026-10-02", "", "", "ACTIVE", "", "Essai"])
    questions = wb.create_sheet("OPEN_QUESTIONS")
    questions.append(["ID", "Question", "Date", "Statut", "Source"])
    questions.append(["Q-001", "L'arme se lance-t-elle ?", "2026-10-03", "OUVERTE", ""])
    questions.append(["Q-002", "Quelle résolution cible ?", "2026-10-03", "OUVERTE", ""])
    if extra_question:
        questions.append(["Q-003", "Combien de niveaux ?", "2026-10-04", "OUVERTE", ""])
    changelog = wb.create_sheet("CHANGELOG")
    changelog.append(["Date", "Type de modification", "Élément concerné", "Ancienne information", "Nouvelle information",
                      "Origine de la modification"])
    changelog.append(["2026-10-01", "Structure", "Classeur", "Aucune", "Création", "Essai"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""Samae en local (1.15.0) : classeur local (lecture, écriture ciblée, verrou, conflit) et dépôt Git local du jeu."""

from __future__ import annotations

import datetime as dt
import io
import shutil
import subprocess
import zipfile

import pytest

from src.config import ConfigError, Settings
from src.services.meetings import Actor, PermissionDenied
from src.services.repo_sync import RepoSyncService
from src.services.tracker import TrackerError, TrackerService
from src.tracker import feat as feat_cli
from src.tracker.checks import recalc_pending, sheets_from_xlsx, verify_workbook
from src.tracker.feat_store import FeatError, Planner
from src.tracker.game_repo import LocalGitRepo, RepoSourceError
from src.tracker.local_file import LocalWorkbook, WorkbookConflict, WorkbookFileError, WorkbookLocked, WorkbookMissing, sha256
from src.tracker.xlsx_patch import FormulaCell, patch_workbook
from src.tracker.workbook import inspect_workbook
from tests import lunasteh_fixture as fixture

ADMIN = Actor(1, "Romain", True, 42)
MEMBER = Actor(2, "Bob", False, 42)
TODAY = dt.date(2026, 11, 28)


def workbook_with_chart() -> bytes:
    """Le classeur de test avec un graphique dans le DASHBOARD et une formule, comme le vrai."""
    from openpyxl import load_workbook
    from openpyxl.chart import BarChart, Reference

    wb = load_workbook(io.BytesIO(fixture.xlsx()))
    dash = wb["DASHBOARD"]
    dash["K5"] = "=COUNTA(FEATURES!A3:A)"
    chart = BarChart()
    chart.add_data(Reference(dash, min_col=2, min_row=12, max_col=8, max_row=14))
    dash.add_chart(chart, "K12")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "classeur" / "GAME DESIGN DATABASE — LUNASTEH.xlsx"
    path.parent.mkdir()
    path.write_bytes(workbook_with_chart())
    return path


# --- Écriture ciblée ----------------------------------------------------------------------------------


def test_patch_changes_only_the_target_cells_and_keeps_the_chart():
    data = workbook_with_chart()
    new = patch_workbook(data, {"FEATURES": {"I4": "EN COURS", "A6": "FEAT-004", "B6": "Texte <spécial> & « guillemets »"}})
    before, after = zipfile.ZipFile(io.BytesIO(data)), zipfile.ZipFile(io.BytesIO(new))
    changed = {i.filename for i in before.infolist() if before.read(i.filename) != after.read(i.filename)}
    assert "xl/worksheets/sheet2.xml" in changed and changed <= {"xl/worksheets/sheet2.xml", "xl/workbook.xml"}
    assert inspect_workbook(new).drawings == inspect_workbook(data).drawings != []
    sheets = sheets_from_xlsx(new)
    assert sheets["FEATURES"][3][8] == "EN COURS" and sheets["FEATURES"][5][:2] == ["FEAT-004", "Texte <spécial> & « guillemets »"]
    assert recalc_pending(new)
    from openpyxl import load_workbook

    assert load_workbook(io.BytesIO(new))["DASHBOARD"]["K5"].value == "=COUNTA(FEATURES!A3:A)"


def test_patch_never_overwrites_a_formula():
    with pytest.raises(FormulaCell):
        patch_workbook(workbook_with_chart(), {"DASHBOARD": {"K5": "12"}})


# --- Fichier local : manquant, verrouillé, modifié en même temps --------------------------------------


def test_missing_file(tmp_path):
    with pytest.raises(WorkbookMissing, match="TRACKER_WORKBOOK_PATH"):
        LocalWorkbook(tmp_path / "absent.xlsx").read()


def test_incomplete_file_is_treated_as_busy(tmp_path):
    path = tmp_path / "en-cours.xlsx"
    path.write_bytes(b"")  # fichier iCloud pas encore téléchargé, ou en cours d'enregistrement
    with pytest.raises(WorkbookLocked):
        LocalWorkbook(path).read()


@pytest.mark.parametrize("lock_name", ["~$GAME DESIGN DATABASE — LUNASTEH.xlsx", ".~lock.GAME DESIGN DATABASE — LUNASTEH.xlsx#"])
def test_open_in_excel_or_libreoffice_blocks_writing(book, lock_name):
    workbook = LocalWorkbook(book, backup_dir=book.parent / "sauvegardes")
    snapshot = workbook.read()
    (book.parent / lock_name).write_text("verrou")
    with pytest.raises(WorkbookLocked, match="fermez-le"):
        workbook.write(patch_workbook(snapshot.data, {"FEATURES": {"I4": "EN COURS"}}), expected_sha256=snapshot.sha256)
    assert book.read_bytes() == snapshot.data


def test_concurrent_modification_is_refused(book):
    workbook = LocalWorkbook(book, backup_dir=book.parent / "sauvegardes")
    snapshot = workbook.read()
    book.write_bytes(patch_workbook(snapshot.data, {"FEATURES": {"L3": "modifié par quelqu'un"}}))  # autre enregistrement
    with pytest.raises(WorkbookConflict, match="rien n'a été écrit"):
        workbook.write(patch_workbook(snapshot.data, {"FEATURES": {"I4": "EN COURS"}}), expected_sha256=snapshot.sha256)
    assert "modifié par quelqu'un" in sheets_from_xlsx(book.read_bytes())["FEATURES"][2]


def test_write_backs_up_and_replaces_atomically(book):
    workbook = LocalWorkbook(book, backup_dir=book.parent / "sauvegardes")
    snapshot = workbook.read()
    saved = workbook.write(patch_workbook(snapshot.data, {"FEATURES": {"I4": "EN COURS"}}), expected_sha256=snapshot.sha256)
    assert saved.read_bytes() == snapshot.data and sha256(book.read_bytes()) != snapshot.sha256
    assert not list(book.parent.glob("*.tmp"))
    with pytest.raises(WorkbookFileError, match="illisible"):
        workbook.write(b"pas un classeur", expected_sha256=sha256(book.read_bytes()))
    assert sheets_from_xlsx(book.read_bytes())["FEATURES"][3][8] == "EN COURS"


# --- FEAT-xxx : lecture, ajout, mise à jour ------------------------------------------------------------


def test_planner_adds_and_updates_with_changelog():
    planner = Planner(fixture.sheets(), today=TODAY)
    assert planner.get("FEATURES", "FEAT-002")["Statut"] == "PROPOSÉ"
    assert planner.next_key("FEATURES") == "FEAT-004"
    key = planner.add("FEATURES", {"Nom de la fonctionnalité": "Grappin", "Catégorie": "gameplay", "Statut": "à discuter"}, origin="test")
    assert key == "FEAT-004"
    assert planner.update("FEATURES", "FEAT-002", {"Statut": "en cours"}, origin="test") == ["Statut"]
    data = patch_workbook(fixture.xlsx(), planner.edits)
    sheets = sheets_from_xlsx(data)
    assert sheets["FEATURES"][5][:3] == ["FEAT-004", "Grappin", "Gameplay"] and sheets["FEATURES"][5][9] == "28/11/2026"
    assert sheets["FEATURES"][3][8] == "EN COURS"
    changelog = sheets["CHANGELOG"]
    assert changelog[-2][:3] == ["28/11/2026", "Ajout", "FEATURES : FEAT-004"]
    assert changelog[-1][1:3] == ["Modification", "FEATURES : FEAT-002 (Statut)"] and "PROPOSÉ" in changelog[-1][3]
    report = verify_workbook(sheets, today=TODAY, pending_recalc=recalc_pending(data))
    assert report.ok and not [f for f in report.warnings if f.code == "dashboard"]


@pytest.mark.parametrize(
    ("values", "message"),
    [({"Nom de la fonctionnalité": "X", "Catégorie": "Gameplay", "Statut": "Fini"}, "valeur possible"),
     ({"Nom de la fonctionnalité": "X", "Statut": "PROPOSÉ"}, "Catégorie"),
     ({"Colonne inventée": "X"}, "introuvable")],
)
def test_planner_refuses_invalid_rows(values, message):
    with pytest.raises(FeatError, match=message):
        Planner(fixture.sheets(), today=TODAY).add("FEATURES", values, origin="test")


def test_command_line_offline(book, capsys):
    assert feat_cli.main(["--classeur", str(book), "liste"]) == 0
    assert "FEAT-002" in capsys.readouterr().out
    assert feat_cli.main(["--classeur", str(book), "statut", "FEAT-002", "en cours"], confirm=lambda _: "non") == 1
    assert "PROPOSÉ" in sheets_from_xlsx(book.read_bytes())["FEATURES"][3]  # annulé : rien n'est écrit
    assert feat_cli.main(["--classeur", str(book), "--oui", "statut", "FEAT-002", "en cours"]) == 0
    assert feat_cli.main(["--classeur", str(book), "--oui", "ajouter", "--nom", "Grappin", "--categorie", "Gameplay"]) == 0
    assert feat_cli.main(["--classeur", str(book), "voir", "FEAT-004"]) == 0
    out = capsys.readouterr().out
    assert "Grappin" in out and "sauvegardée" in out
    assert feat_cli.main(["--classeur", str(book), "--oui", "statut", "FEAT-002", "FINI"]) == 1
    assert feat_cli.main(["--classeur", str(book.parent / "absent.xlsx"), "liste"]) == 2
    assert inspect_workbook(book.read_bytes()).drawings  # le graphique est toujours là
    capsys.readouterr()


# --- Depuis Discord : import local, validation, écriture -------------------------------------------------


@pytest.fixture
def service(db, tmp_path, book):
    tracker = TrackerService(db, tmp_path / "tracker", backup_dir=tmp_path / "backups", workbook_path=book,
                             now=lambda: dt.datetime(2026, 11, 28, 12, tzinfo=dt.UTC))
    data, name = tracker.read_local()
    tracker.apply_import(data, name, ADMIN)
    return tracker


def test_validated_changes_are_written_to_the_local_workbook(service, book):
    change = service.propose_update("FEATURES", "FEAT-001", MEMBER, "Statut", "EN COURS", "commit abc")
    added = service.propose_add("FEATURES", MEMBER, title="Grappin", status="PROPOSÉ")
    service.approve(change.id, ADMIN)
    service.approve(added.id, ADMIN)
    with pytest.raises(PermissionDenied):
        service.write_back(MEMBER)  # réservé aux admins
    snapshot, planner, changes = service.plan_write_back()
    assert len(changes) == 2 and planner.edits
    result = service.write_back(ADMIN)
    assert result["changes"] == 2 and result["backup"].is_file()
    sheets = sheets_from_xlsx(book.read_bytes())
    assert sheets["FEATURES"][2][8] == "EN COURS"
    assert any(row[:2] == ["FEAT-004", "Grappin"] for row in sheets["FEATURES"])
    assert inspect_workbook(book.read_bytes()).drawings
    # La base suit le fichier : rien à réécrire ensuite.
    with pytest.raises(TrackerError, match="Rien à écrire"):
        service.write_back(ADMIN)


def test_write_back_refuses_a_workbook_changed_since_import(service, book):
    change = service.propose_update("FEATURES", "FEAT-001", MEMBER, "Statut", "EN COURS")
    service.approve(change.id, ADMIN)
    book.write_bytes(patch_workbook(book.read_bytes(), {"FEATURES": {"L3": "note ajoutée dans Excel"}}))
    with pytest.raises(TrackerError, match="Réimportez"):
        service.write_back(ADMIN)


def test_no_local_workbook_configured(db, tmp_path):
    tracker = TrackerService(db, tmp_path / "t")
    with pytest.raises(TrackerError, match="TRACKER_WORKBOOK_PATH"):
        tracker.read_local()


# --- Dépôt Git local du jeu -----------------------------------------------------------------------------

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git absent")


def _git(path, *args):
    env = {"GIT_AUTHOR_NAME": "Alice", "GIT_AUTHOR_EMAIL": "a@example.invalid", "GIT_COMMITTER_NAME": "Alice",
           "GIT_COMMITTER_EMAIL": "a@example.invalid", "GIT_AUTHOR_DATE": "2026-11-27T10:00:00+01:00",
           "GIT_COMMITTER_DATE": "2026-11-27T10:00:00+01:00"}
    import os

    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, env={**os.environ, **env})


@pytest.fixture
def game_repo(tmp_path):
    repo = tmp_path / "jeu"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "saut.gd").write_text("extends Node\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "FEAT-001 : premières animations du saut")
    (repo / "arbre.gd").write_text("extends Node\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "Merge branch 'feat-003-arbre'\n\nTermine FEAT-003")
    return repo


@needs_git
def test_local_repo_is_read_without_network(game_repo):
    branch, commits, pulls = LocalGitRepo(game_repo).read(None)
    assert branch == "main" and pulls == [] and len(commits) == 2
    assert commits[0]["commit"]["committer"]["date"] == "2026-11-27T09:00:00Z" and commits[0]["html_url"] is None


@needs_git
async def test_sync_from_the_local_repo_proposes_statuses(db, service, game_repo):
    sync = RepoSyncService(db, service, source=LocalGitRepo(game_repo), now=lambda: dt.datetime(2026, 11, 28, tzinfo=dt.UTC))
    assert sync.enabled and sync.local and sync.repository == "local:jeu"
    result = await sync.sync()
    proposals = {(c.row_key, next(iter(c.payload.values()))) for c in result.proposals}
    assert proposals == {("FEAT-001", "EN COURS"), ("FEAT-003", "TERMINÉ")}
    assert (await sync.sync()).proposals == []  # déjà lu


def test_local_repo_errors(tmp_path):
    with pytest.raises(RepoSourceError, match="GAME_REPO_PATH"):
        LocalGitRepo(tmp_path / "absent").read(None)
    (tmp_path / "pas-git").mkdir()
    if shutil.which("git"):
        with pytest.raises(RepoSourceError, match="pas un dépôt Git"):
            LocalGitRepo(tmp_path / "pas-git").read(None)
    with pytest.raises(RepoSourceError, match="Git n'est pas installé"):
        LocalGitRepo(tmp_path / "pas-git", git="git-inexistant-samae").read(None)


# --- Réglages --------------------------------------------------------------------------------------------


def test_local_settings(tmp_path):
    base = {"DISCORD_BOT_TOKEN": "x" * 60}
    settings = Settings.from_env({**base, "TRACKER_WORKBOOK_PATH": r"C:\jeu\LUNASTEH.xlsx", "GAME_REPO_PATH": r"D:\jeu",
                                  "GAME_REPO_SYNC_MINUTES": "30"}, project_root=tmp_path)
    assert (settings.tracker_workbook_path, settings.game_repo_path, settings.github_sync_interval_minutes) == (
        r"C:\jeu\LUNASTEH.xlsx", r"D:\jeu", 30)
    with pytest.raises(ConfigError, match="TRACKER_WORKBOOK_PATH"):
        Settings.from_env({**base, "TRACKER_WORKBOOK_PATH": r"C:\jeu\notes.txt"}, project_root=tmp_path)


def test_bot_never_uses_github_implicitly(tmp_path):
    from src.database import Database
    from src.discord_bot.bot import SaeBot

    db = Database(tmp_path / "b.sqlite3")
    try:
        settings = Settings.from_env({"GITHUB_WEBHOOK_SECRET": "s" * 32, "DATABASE_PATH": str(tmp_path / "b.sqlite3")},
                                     require_token=False, project_root=tmp_path)
        bot = SaeBot(settings, db)
        assert not bot.repo_sync.enabled  # les webhooks GitHub ne déclenchent plus aucune lecture de GitHub
        local = Settings.from_env({"GAME_REPO_PATH": str(tmp_path), "GITHUB_SYNC_REPOSITORY": "a/b",
                                   "DATABASE_PATH": str(tmp_path / "b.sqlite3")}, require_token=False, project_root=tmp_path)
        assert SaeBot(local, db).repo_sync.local  # le dépôt local est prioritaire
    finally:
        db.close()

"""Profils des membres (1.23.0) : droits, confidentialité, historique, contexte de l'IA, migration v21."""

from __future__ import annotations

import pytest

from src.database.connection import MIGRATIONS, Database
from src.database.profiles import ProfileRepository
from src.services.meetings import Actor, PermissionDenied
from src.services.profiles import ProfileError, ProfileService

CHEF = Actor(1, "Bastien", is_admin=True)
MAXIME = Actor(2, "Maxime")
ARTHUR = Actor(3, "Arthur")


@pytest.fixture
def service():
    db = Database(":memory:")
    svc = ProfileService(ProfileRepository(db))
    for actor in (CHEF, MAXIME, ARTHUR):
        svc.admin_set(CHEF, actor.user_id, "nom", actor.name)
    yield svc
    db.close()


def test_migration_v21_only_creates_tables(tmp_path):
    statements = [part.strip().split()[0].upper() for part in MIGRATIONS[20].split(";") if part.strip()]
    assert set(statements) == {"CREATE"}
    db = Database(tmp_path / "samae.sqlite3")
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"member_profiles", "member_profile_history"} <= tables
    db.close()


def test_only_admins_write_official_fields(service):
    with pytest.raises(PermissionDenied):
        service.admin_set(MAXIME, ARTHUR.user_id, "role", "Graphiste")
    with pytest.raises(PermissionDenied):  # pas même pour soi
        service.update_own(MAXIME, "role", "Chef de projet")
    assert service.admin_set(CHEF, MAXIME.user_id, "role", "Principal contributeur")
    assert service.repo.get(MAXIME.user_id).role_status == "à confirmer"  # jamais confirmé implicitement


def test_nobody_writes_declared_fields_for_someone_else(service):
    with pytest.raises(PermissionDenied):
        service.admin_set(CHEF, ARTHUR.user_id, "competences", "Python")
    service.update_own(ARTHUR, "competences", "Pygame")
    assert service.repo.get(ARTHUR.user_id).skills == "Pygame"


def test_declared_fields_are_private_by_default_and_availability_always(service):
    service.update_own(ARTHUR, "competences", "Pygame")
    service.update_own(ARTHUR, "disponibilites", "mercredi soir")
    other = dict(service.view(MAXIME, ARTHUR.user_id).lines)
    assert "Compétences déclarées" not in other and "Disponibilités (privé)" not in other
    assert service.view(MAXIME, ARTHUR.user_id).hidden == 3  # compétences, disponibilités, visibilité
    service.update_own(ARTHUR, "visibilite", "equipe")
    other = dict(service.view(MAXIME, ARTHUR.user_id).lines)
    assert other["Compétences déclarées"] == "Pygame" and "Disponibilités (privé)" not in other
    own = dict(service.view(ARTHUR, ARTHUR.user_id).lines)
    assert own["Disponibilités (privé)"] == "mercredi soir"


def test_role_shows_its_status_and_unknown_role_is_to_confirm(service):
    assert dict(service.view(MAXIME, ARTHUR.user_id).lines)["Rôle dans le projet"] == "à confirmer"
    service.admin_set(CHEF, CHEF.user_id, "role", "Chef de projet")
    service.admin_set(CHEF, CHEF.user_id, "statut_role", "confirmé")
    assert dict(service.view(ARTHUR, CHEF.user_id).lines)["Rôle dans le projet"] == "Chef de projet (confirmé)"


@pytest.mark.parametrize(("field", "value"), [("statut_role", "validé"), ("visibilite", "public"), ("inconnu", "x")])
def test_invalid_values_are_refused(service, field, value):
    actor = CHEF if field == "statut_role" else ARTHUR
    with pytest.raises((ProfileError, PermissionDenied)):
        (service.admin_set(actor, ARTHUR.user_id, field, value) if field == "statut_role"
         else service.update_own(actor, field, value))


def test_history_keeps_old_values_and_is_restricted(service):
    service.admin_set(CHEF, ARTHUR.user_id, "role", "Développeur")
    service.admin_set(CHEF, ARTHUR.user_id, "role", "Développeur gameplay")
    service.update_own(ARTHUR, "disponibilites", "lundi")
    assert not service.admin_set(CHEF, ARTHUR.user_id, "role", "Développeur gameplay")  # rien n'a changé
    own = service.history(ARTHUR, ARTHUR.user_id)
    assert [(c.field, c.old_value, c.new_value) for c in own[:3]] == [
        ("availability", "", "lundi"), ("role", "Développeur", "Développeur gameplay"), ("role", "", "Développeur")]
    with pytest.raises(PermissionDenied):
        service.history(MAXIME, ARTHUR.user_id)
    seen_by_admin = service.history(CHEF, ARTHUR.user_id)
    assert seen_by_admin[0].old_value == seen_by_admin[0].new_value == "(privé)"


def test_ai_context_gives_own_profile_and_only_public_fields_of_others(service):
    service.admin_set(CHEF, MAXIME.user_id, "role", "Principal contributeur")
    service.update_own(MAXIME, "disponibilites", "jeudi")
    service.update_own(ARTHUR, "disponibilites", "secret du mardi")
    own = service.context_passages("Quelles sont mes missions ?", MAXIME.user_id)
    assert any("jeudi" in p.text for p in own)
    team = service.context_passages("Qui est responsable du gameplay dans l'équipe ?", MAXIME.user_id)
    assert team and all("secret du mardi" not in p.text for p in team)
    assert service.context_passages("Quel est le moteur du jeu ?", MAXIME.user_id) == []

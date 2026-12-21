"""Profils des membres (1.23.0, docs/profils.md) : logique sans discord.py.

Règles (consignes de l'équipe) :

* l'identifiant Discord est la référence, jamais le pseudonyme ;
* **champs officiels** (nom affiché, rôle, statut du rôle, responsabilités, missions) : seuls les
  administrateurs du bot les écrivent ; un rôle reste « à confirmer » tant qu'un administrateur ne l'a pas
  confirmé ;
* **champs déclarés** (compétences, intérêts, disponibilités) : seul le membre les écrit pour lui-même ;
  Samae ne déduit jamais une compétence ;
* confidentialité : compétences et intérêts sont privés par défaut (visibilité « equipe » au choix du
  membre) ; les disponibilités ne sont visibles que par le membre ;
* aucun classement, aucune statistique de productivité, aucun profilage : le profil ne contient que ce qui
  a été écrit par le membre ou par un administrateur, et chaque changement est historisé.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.database.profiles import ProfileChange, ProfileRepository, ProfileRow
from src.services.knowledge import Passage, normalize
from src.services.meetings import Actor, MeetingError, PermissionDenied

MAX_VALUE_CHARS = 300
ROLE_STATUSES = ("confirmé", "à confirmer")
VISIBILITIES = ("prive", "equipe")


@dataclass(frozen=True)
class Field:
    column: str
    label: str
    official: bool  # True : administrateurs ; False : le membre lui-même
    private: bool = False  # True : jamais montré aux autres membres (disponibilités)
    shared_if_public: bool = False  # montré à l'équipe seulement si le membre a choisi la visibilité « equipe »


FIELDS: dict[str, Field] = {
    "nom": Field("display_name", "Nom", official=True),
    "role": Field("role", "Rôle dans le projet", official=True),
    "statut_role": Field("role_status", "Statut du rôle", official=True),
    "responsabilites": Field("responsibilities", "Responsabilités", official=True),
    "missions_en_cours": Field("missions_current", "Missions en cours", official=True),
    "missions_terminees": Field("missions_done", "Missions terminées", official=True),
    "competences": Field("skills", "Compétences déclarées", official=False, shared_if_public=True),
    "interets": Field("interests", "Domaines d'intérêt", official=False, shared_if_public=True),
    "disponibilites": Field("availability", "Disponibilités (privé)", official=False, private=True),
    "visibilite": Field("visibility", "Visibilité des compétences et intérêts", official=False),
}
OFFICIAL_FIELDS = tuple(k for k, f in FIELDS.items() if f.official)
DECLARED_FIELDS = tuple(k for k, f in FIELDS.items() if not f.official)

# Questions qui parlent de soi (« mon rôle », « mes missions ») ou de l'équipe (« qui s'occupe de… »).
_SELF = re.compile(r"\b(je|j|moi|mon|ma|mes|me)\b")
_TEAM = re.compile(r"\b(equipe|membres?|roles?|qui|responsables?|chef|profils?|competences?|missions?)\b")


class ProfileError(MeetingError):
    title = "Profil"


@dataclass(frozen=True)
class ProfileView:
    """Ce qu'une personne a le droit de voir d'un profil : (libellé, valeur), valeurs vides omises."""

    user_id: int
    name: str
    lines: tuple[tuple[str, str], ...]
    hidden: int  # champs renseignés mais masqués pour cette personne
    updated_at: str


class ProfileService:
    def __init__(self, repo: ProfileRepository) -> None:
        self.repo = repo

    # --- Lecture ---------------------------------------------------------------------

    def view(self, viewer: Actor, user_id: int) -> ProfileView | None:
        row = self.repo.get(user_id)
        if row is None:
            return None
        own = viewer.user_id == row.user_id
        lines, hidden = [], 0
        for key, spec in FIELDS.items():
            value = getattr(row, spec.column)
            if not value or key in ("nom", "statut_role"):
                continue
            if key == "role":
                value = f"{value} ({row.role_status})"
            if not own and (spec.private or (spec.shared_if_public and row.visibility != "equipe") or key == "visibilite"):
                hidden += 1
                continue
            lines.append((spec.label, value))
        if not row.role:
            lines.insert(0, ("Rôle dans le projet", "à confirmer"))
        return ProfileView(row.user_id, row.display_name or f"membre {row.user_id}", tuple(lines), hidden, row.updated_at)

    def team(self, viewer: Actor) -> list[ProfileView]:
        return [v for r in self.repo.all() if (v := self.view(viewer, r.user_id)) is not None]

    def history(self, viewer: Actor, user_id: int, limit: int = 15) -> list[ProfileChange]:
        if viewer.user_id != user_id and not viewer.is_admin:
            raise PermissionDenied("Seuls le membre et les administrateurs voient l'historique d'un profil.")
        changes = self.repo.history(user_id, limit)
        if viewer.user_id != user_id:  # un administrateur ne voit pas l'ancienne valeur des disponibilités
            changes = [c if c.field != "availability" else
                       ProfileChange(c.user_id, c.field, "(privé)", "(privé)", c.changed_by, c.changed_by_name, c.changed_at)
                       for c in changes]
        return changes

    # --- Écriture --------------------------------------------------------------------

    def update_own(self, actor: Actor, field: str, value: str) -> bool:
        """Le membre écrit un de ses champs déclarés (compétences, intérêts, disponibilités, visibilité)."""
        spec = self._field(field)
        if spec.official:
            raise PermissionDenied(f"« {spec.label} » est un champ officiel : un administrateur le renseigne.")
        return self._write(actor, actor.user_id, field, spec, value)

    def admin_set(self, actor: Actor, user_id: int, field: str, value: str) -> bool:
        """Un administrateur écrit un champ officiel (le profil est créé s'il n'existe pas)."""
        if not actor.is_admin:
            raise PermissionDenied("Seul un administrateur modifie le rôle, les responsabilités ou les missions d'un membre.")
        spec = self._field(field)
        if not spec.official:
            raise PermissionDenied(f"« {spec.label} » est déclaré par le membre lui-même : personne ne l'écrit à sa place.")
        return self._write(actor, user_id, field, spec, value)

    def _field(self, field: str) -> Field:
        spec = FIELDS.get(field)
        if spec is None:
            raise ProfileError(f"Champ inconnu : {field}. Champs : {', '.join(FIELDS)}.")
        return spec

    def _write(self, actor: Actor, user_id: int, field: str, spec: Field, value: str) -> bool:
        value = " ".join((value or "").split())
        if len(value) > MAX_VALUE_CHARS:
            raise ProfileError(f"Valeur trop longue ({len(value)} caractères, maximum {MAX_VALUE_CHARS}).")
        if field == "statut_role" and value not in ROLE_STATUSES:
            raise ProfileError("Statut du rôle : « confirmé » ou « à confirmer ».")
        if field == "visibilite" and value not in VISIBILITIES:
            raise ProfileError("Visibilité : « prive » (vous seul) ou « equipe » (compétences et intérêts visibles par l'équipe).")
        return self.repo.set_field(user_id, spec.column, value, actor.user_id, actor.name)

    # --- Contexte de l'IA ------------------------------------------------------------

    def context_passages(self, question: str, asker_id: int | None) -> list[Passage]:
        """Profils utiles à une question : le sien (tout, puisque la réponse n'est montrée qu'à soi) quand on parle
        de soi ; ceux de l'équipe (champs visibles par tous seulement) quand on parle de l'équipe ou d'un membre."""
        text = normalize(question)
        rows = self.repo.all()
        if not rows:
            return []
        passages = []
        asker = next((r for r in rows if r.user_id == asker_id), None)
        if asker is not None and _SELF.search(text):
            viewer = Actor(asker.user_id, asker.display_name)
            passages.append(_passage(self.view(viewer, asker.user_id), "votre profil", asker))
        named = [r for r in rows if r.display_name and _name_in(r.display_name, text) and r.user_id != asker_id]
        if named or _TEAM.search(text):
            stranger = Actor(0, "équipe")
            team = named or [r for r in rows if r.user_id != asker_id]
            body = "\n".join(_line(self.view(stranger, r.user_id)) for r in team)
            if body:
                passages.append(Passage("Samae › profils des membres", body, reliability=_team_reliability(team), priority=2))
        return passages


def _name_in(name: str, text: str) -> bool:
    words = [w for w in re.findall(r"[a-z]{3,}", normalize(name))]
    return bool(words) and all(re.search(rf"\b{re.escape(w)}\b", text) for w in words[:1])


def _line(view: ProfileView | None) -> str:
    if view is None:
        return ""
    return f"- {view.name} : " + " ; ".join(f"{label} : {value}" for label, value in view.lines)


def _passage(view: ProfileView | None, label: str, row: ProfileRow) -> Passage:
    return Passage(f"Samae › {label} ({view.name if view else row.user_id})", _line(view)[2:],
                   reliability=_team_reliability([row]), priority=2)


def _team_reliability(rows: list[ProfileRow]) -> str:
    if rows and all(r.role_status == "confirmé" or not r.role for r in rows):
        return "profil : rôles confirmés par un administrateur, compétences déclarées par chaque membre"
    return "profil : certains rôles restent à confirmer, compétences déclarées par chaque membre"

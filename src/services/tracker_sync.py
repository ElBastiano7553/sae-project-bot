"""Synchronisation automatique du Google Sheet (1.24.0, docs/suivi-excel.md › Synchronisation automatique).

Samae garde une copie locale du classeur (lignes du suivi en base) et vérifie toutes les ``TRACKER_SYNC_MINUTES``
(10 par défaut) si le Google Sheet a changé :

* le fichier complet est téléchargé (export .xlsx du lien public), lu, et son **contenu** (lignes, en-têtes,
  listes de statuts) comparé par empreinte SHA-256 à la dernière version importée : identique, rien n'est
  réimporté ni recalculé (le fichier lui-même change à chaque export Google, son empreinte ne sert à rien) ;
* différent : il est analysé puis importé dans une transaction (même code que ``/suivi action:importer``,
  sauvegarde de la base avant) ; un fichier incomplet ou illisible est refusé **avant** toute écriture, la
  dernière copie valide reste en place ;
* une seule synchronisation à la fois (verrou) ; après un échec, attente croissante (10, 20, 40 min… au plus
  ``MAX_BACKOFF_MINUTES``) ;
* une ligne modifiée par une proposition validée mais pas encore écrite dans le Google Sheet garde sa version
  Samae ; quand le Sheet contient la même chose (report à la main), la proposition est notée « reportée ».

L'état (dernière réussite, dernière vérification, empreinte, erreur) est gardé dans ``kv_store`` et affiché par
``/suivi action:synchro``. Le Context Manager l'utilise pour dire de quand datent les données.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass

from src.database.conversation_memory import ConversationMemoryRepository
from src.database.repositories import KeyValueRepository
from src.services.meetings import Actor
from src.services.tracker import MAX_WORKBOOK_BYTES, TrackerError, TrackerService
from src.tracker.google import GoogleSheetError
from src.tracker.workbook import inspect_workbook, read_rows

log = logging.getLogger(__name__)

STATE_KEY = "tracker_sync.state"
DEFAULT_INTERVAL_MINUTES = 10
MAX_BACKOFF_MINUTES = 60
STALE_AFTER = dt.timedelta(hours=1)
SYNC_ACTOR = Actor(0, "Synchronisation automatique du Google Sheet", is_admin=True)
SOURCE_NAME = "Google Sheet (synchronisation automatique)"


@dataclass
class SyncState:
    last_check_at: str = ""  # dernière tentative (réussie ou non)
    last_success_at: str = ""  # dernière vérification réussie (inchangé ou importé)
    last_import_at: str = ""  # dernier import effectif (contenu changé)
    sha256: str = ""
    rows: int = 0
    failures: int = 0
    last_error: str = ""
    last_result: str = ""  # « inchangé », « importé (+3 nouvelles, 2 modifiées) », « échec : … »


@dataclass(frozen=True)
class SyncResult:
    changed: bool
    message: str
    counts: dict | None = None


class TrackerSync:
    def __init__(
        self,
        tracker: TrackerService,
        state: KeyValueRepository,
        proposals: ConversationMemoryRepository,
        download: Callable[[], Awaitable[bytes]],
        *,
        interval_minutes: int = DEFAULT_INTERVAL_MINUTES,
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self.tracker = tracker
        self.kv = state
        self.proposals = proposals
        self.download = download
        self.interval = dt.timedelta(minutes=max(1, interval_minutes))
        self._now = now
        self._lock = asyncio.Lock()

    # --- État ---------------------------------------------------------------------------

    def state(self) -> SyncState:
        raw = self.kv.get(STATE_KEY)
        if not raw:
            last = self.tracker.repo.last_import()
            return SyncState(sha256=last.source_hash if last else "", last_import_at=last.imported_at if last else "")
        try:
            return SyncState(**{k: v for k, v in json.loads(raw).items() if k in SyncState.__dataclass_fields__})
        except (ValueError, TypeError):
            return SyncState()

    def _save(self, state: SyncState) -> None:
        self.kv.set(STATE_KEY, json.dumps(asdict(state), ensure_ascii=False))

    def next_delay_seconds(self) -> float:
        """Attente avant la prochaine vérification : l'intervalle, doublé à chaque échec consécutif (plafonné)."""
        base = self.interval.total_seconds() / 60
        failures = self.state().failures
        minutes = min(base * 2 ** min(failures, 6), max(MAX_BACKOFF_MINUTES, base)) if failures else base
        return minutes * 60

    def freshness_note(self) -> str:
        """Phrase pour l'IA et les membres : de quand datent les données du suivi (vide si elles sont à jour)."""
        state = self.state()
        if not state.last_success_at:
            last = self.tracker.repo.last_import()
            return f"Suivi importé le {last.imported_at[:16]} (UTC), pas encore synchronisé automatiquement." if last else ""
        try:
            age = self._now() - dt.datetime.fromisoformat(state.last_success_at)
        except ValueError:
            return ""
        if age <= STALE_AFTER:
            return ""
        return (f"Attention : le suivi n'a pas pu être relu depuis le {state.last_success_at[:16].replace('T', ' ')} "
                f"(UTC) ; les informations ne sont peut-être pas à jour.")

    # --- Synchronisation ----------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._lock.locked()

    async def run_once(self, *, force: bool = False) -> SyncResult:
        """Vérifie le Google Sheet et importe si son contenu a changé. ``force`` : réimporte même à empreinte identique."""
        if self._lock.locked():
            return SyncResult(False, "Une synchronisation est déjà en cours : rien n'a été lancé en plus.")
        async with self._lock:
            state = self.state()
            state.last_check_at = self._now().isoformat(timespec="seconds")
            try:
                data = await self.download()
            except (GoogleSheetError, OSError, asyncio.TimeoutError) as exc:
                return self._fail(state, str(exc) or type(exc).__name__)
            try:
                # Lecture du fichier hors de la boucle Discord (openpyxl est lent) : un fichier illisible ou tronqué
                # est refusé avant toute écriture.
                rows, digest = await asyncio.to_thread(self._read, data)
            except TrackerError as exc:
                return self._fail(state, str(exc))
            if digest == state.sha256 and not force:
                state.failures, state.last_error = 0, ""
                state.last_success_at = state.last_check_at
                state.last_result = "inchangé"
                self._save(state)
                return SyncResult(False, "Google Sheet inchangé depuis la dernière synchronisation : rien à importer.")
            try:
                # L'import (SQLite, une transaction) reste dans la boucle, comme /suivi action:importer.
                counts = self.tracker.apply_import(data, SOURCE_NAME, SYNC_ACTOR, keep=self._unwritten_rows(rows))
            except TrackerError as exc:
                return self._fail(state, str(exc))
            except Exception as exc:  # erreur inattendue : jamais de copie à moitié écrite (transaction)
                log.exception("Synchronisation du suivi : import impossible")
                return self._fail(state, f"import impossible ({type(exc).__name__})")
            state.sha256, state.failures, state.last_error = digest, 0, ""
            state.last_success_at = state.last_import_at = state.last_check_at
            state.rows = len(self.tracker.repo.all_rows())
            state.last_result = (f"importé : {counts.get('new', 0)} nouvelle(s), {counts.get('changed', 0)} modifiée(s), "
                                 f"{counts.get('kept', 0)} gardée(s) en version Samae")
            self._save(state)
            log.info("Synchronisation du suivi : %s (empreinte %s…)", state.last_result, digest[:12])
            return SyncResult(True, f"Google Sheet {state.last_result}.", counts)

    @staticmethod
    def _read(data: bytes) -> tuple[dict[str, list], str]:
        """Lignes lues et **empreinte du contenu**. Pas celle du fichier : Google produit un .xlsx différent à
        chaque export (dates internes du zip ; constaté le 21/12/2026 : deux exports à 3 s d'écart, tailles et
        empreintes différentes). L'empreinte couvre les lignes, les en-têtes, les formules et les listes de statuts."""
        if len(data) > MAX_WORKBOOK_BYTES:
            raise TrackerError("Fichier trop gros.")
        try:
            info = inspect_workbook(data, SOURCE_NAME)
            rows = read_rows(data, info)
        except Exception as exc:  # zip tronqué, format inattendu
            raise TrackerError(f"classeur illisible ({type(exc).__name__}), probablement un téléchargement incomplet") from exc
        structure = [(s.name, [(c.header, c.formulas, list(c.validation or ())) for c in s.columns]) for s in info.sheets]
        content = json.dumps({"rows": rows, "structure": structure}, ensure_ascii=False, sort_keys=True, default=str)
        return rows, hashlib.sha256(content.encode()).hexdigest()

    def _unwritten_rows(self, rows: dict[str, list]) -> set[tuple[str, str]]:
        """Lignes de propositions validées mais pas encore dans le Sheet : protégées, sauf si le Sheet contient
        déjà la même chose (la proposition est alors notée « reportée à la main »)."""
        sheet_records = {(sheet, key): record for sheet, items in rows.items() for _, key, record in items}
        keep: set[tuple[str, str]] = set()
        for proposal in self.proposals.unwritten():
            targets, found = [], True
            for change_id in proposal.change_ids:
                change = self.tracker.repo.change(change_id)
                if change is None or change.status != "applied" or not change.row_key:
                    continue
                targets.append((change.sheet, change.row_key))
                record = sheet_records.get((change.sheet, change.row_key))
                wanted = {k: v for k, v in change.payload.items() if v not in (None, "")}
                if record is None or any(str(record.get(k, "")).strip() != str(v).strip() for k, v in wanted.items()
                                         if k != "Date" and not k.startswith("Date")):
                    found = False
            if targets and found:
                self.proposals.mark_written(proposal.id, "reportee_a_la_main")
            else:
                keep.update(targets)
        return keep

    def _fail(self, state: SyncState, reason: str) -> SyncResult:
        state.failures += 1
        state.last_error = reason[:300]
        state.last_result = f"échec : {state.last_error}"
        self._save(state)
        log.warning("Synchronisation du suivi : échec n°%d (%s) ; dernière copie valide conservée", state.failures, state.last_error)
        return SyncResult(False, f"Synchronisation impossible : {state.last_error}. La dernière copie valide est conservée.")

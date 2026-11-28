"""Accès sûr à la copie locale du classeur (``TRACKER_WORKBOOK_PATH``), sans Internet.

* **fichier manquant** : ``WorkbookMissing``, avec le chemin attendu ;
* **fichier verrouillé** (ouvert dans Excel ou LibreOffice, synchronisation iCloud / OneDrive en cours) :
  ``WorkbookLocked``. Détecté par le fichier verrou d'Office (``~$nom.xlsx``) ou de LibreOffice
  (``.~lock.nom.xlsx#``), ou par le refus d'écriture du système ;
* **modifié en même temps** : toute écriture précise l'empreinte (SHA-256) du contenu lu au départ ;
  si le fichier a changé entre-temps (quelqu'un l'a enregistré), rien n'est écrit (``WorkbookConflict``) ;
* **écriture atomique** : sauvegarde horodatée de la version actuelle, nouveau contenu écrit dans un
  fichier temporaire du même dossier, vérifié (relu par openpyxl), puis substitué d'un coup
  (``os.replace``). Une coupure en plein milieu laisse l'ancien fichier intact.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from src.tracker.workbook import MAX_WORKBOOK_BYTES

BACKUP_KEEP = 30


class WorkbookFileError(Exception):
    """Problème d'accès au classeur local : message en français, destiné à l'équipe."""


class WorkbookMissing(WorkbookFileError):
    pass


class WorkbookLocked(WorkbookFileError):
    pass


class WorkbookConflict(WorkbookFileError):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    sha256: str
    modified_at: dt.datetime

    @property
    def size(self) -> int:
        return len(self.data)


class LocalWorkbook:
    _locks: dict[str, threading.Lock] = {}

    def __init__(self, path: Path | str, *, backup_dir: Path | None = None) -> None:
        self.path = Path(path)
        self.backup_dir = backup_dir or self.path.parent / ".samae-sauvegardes"
        key = str(self.path.resolve()) if self.path.exists() else str(self.path)
        self._lock = self._locks.setdefault(key, threading.Lock())

    def lock_files(self) -> list[Path]:
        """Fichiers verrous laissés par Excel ou LibreOffice pendant que le classeur est ouvert."""
        name = self.path.name
        candidates = [self.path.with_name(f"~${name}"), self.path.with_name(f".~lock.{name}#")]
        if len(name) > 2:
            candidates.append(self.path.with_name(f"~${name[2:]}"))  # forme abrégée (Word, anciennes versions)
        return [p for p in candidates if p.exists()]

    def read(self) -> Snapshot:
        if not self.path.is_file():
            raise WorkbookMissing(
                f"Classeur introuvable : {self.path}. Vérifiez TRACKER_WORKBOOK_PATH (ou que le dossier synchronisé est disponible)."
            )
        try:
            data = self.path.read_bytes()
            mtime = dt.datetime.fromtimestamp(self.path.stat().st_mtime, dt.UTC)
        except PermissionError as exc:
            raise WorkbookLocked(f"Lecture refusée par le système : {self.path} est ouvert ailleurs ou protégé.") from exc
        except OSError as exc:
            raise WorkbookFileError(f"Lecture impossible de {self.path} ({type(exc).__name__}).") from exc
        if len(data) > MAX_WORKBOOK_BYTES:
            raise WorkbookFileError(f"Classeur trop gros ({len(data) // 1024} Kio).")
        if not data.startswith(b"PK"):
            # Fichier en cours d'écriture ou en attente de téléchargement (iCloud, OneDrive) : pas un .xlsx complet.
            raise WorkbookLocked(f"{self.path.name} n'est pas un .xlsx complet (en cours d'enregistrement ou de synchronisation ?).")
        return Snapshot(data, sha256(data), mtime)

    def _check_unlocked(self) -> None:
        locks = self.lock_files()
        if locks:
            raise WorkbookLocked(
                f"{self.path.name} est ouvert (fichier verrou {locks[0].name}) : fermez-le dans Excel ou LibreOffice, puis réessayez."
            )

    def backup(self, data: bytes, reason: str) -> Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = self.backup_dir / f"{self.path.stem}-{stamp}-{reason}.xlsx"
        target.write_bytes(data)
        backups = sorted(self.backup_dir.glob(f"{self.path.stem}-*.xlsx"))
        for old in backups[:-BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        return target

    def write(self, data: bytes, *, expected_sha256: str, reason: str = "avant-ecriture") -> Path:
        """Remplace le classeur par ``data`` si personne ne l'a modifié depuis la lecture ``expected_sha256``.

        Renvoie le chemin de la sauvegarde de la version remplacée.
        """
        _validate(data)
        with self._lock:  # deux écritures de Samae ne se croisent jamais
            self._check_unlocked()
            current = self.read()
            if current.sha256 != expected_sha256:
                raise WorkbookConflict(
                    f"{self.path.name} a été modifié depuis sa lecture par Samae (enregistré par quelqu'un d'autre ?) : "
                    "rien n'a été écrit. Réimportez-le, puis recommencez."
                )
            saved = self.backup(current.data, reason)
            temp = self.path.with_name(f".{self.path.name}.samae-{os.getpid()}.tmp")
            try:
                with open(temp, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            except PermissionError as exc:
                raise WorkbookLocked(
                    f"Écriture refusée : {self.path.name} est ouvert dans un autre programme. Fermez-le, puis réessayez."
                ) from exc
            except OSError as exc:
                raise WorkbookFileError(f"Écriture impossible de {self.path} ({type(exc).__name__}) : rien n'a été modifié.") from exc
            finally:
                if temp.exists():
                    try:
                        temp.unlink()
                    except OSError:
                        pass
            return saved


def _validate(data: bytes) -> None:
    """Le nouveau contenu doit se relire comme un classeur avant de remplacer l'ancien."""
    from openpyxl import load_workbook

    try:
        load_workbook(io.BytesIO(data), read_only=True).close()
    except Exception as exc:
        raise WorkbookFileError(f"Contenu produit illisible ({type(exc).__name__}) : rien n'a été écrit.") from exc

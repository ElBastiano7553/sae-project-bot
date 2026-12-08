"""Worker IA (1.20.0) : traite la file ``ai_jobs`` une tâche à la fois, sans discord.py.

* Une seule tâche à la fois (verrou en base : une tâche « running » au plus, et une seule boucle).
* Jamais pendant un enregistrement vocal : la transcription (faster-whisper) passe avant l'IA ; une tâche
  commencée est remise en attente sans compter d'essai si un enregistrement démarre.
* Erreurs : indisponibilité du moteur ou réponse invalide → nouvel essai plus tard (délais croissants) jusqu'à
  ``max_attempts`` ; condition définitivement impossible (réunion annulée, transcription supprimée) → échec.
* Redémarrage : les tâches restées « running » sont reprises (``recover``).
* La boucle Discord n'est jamais bloquée : les appels au modèle sont asynchrones (HTTP local) et la préparation
  du texte est légère ; la boucle dort entre deux tâches.
* Les journaux ne contiennent que des identifiants, des états et des types d'erreur, jamais de contenu.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from src.ai.base import AIError, AIUnavailable
from src.database.ai import AIJob, AIJobRepository
from src.services.meeting_minutes import NotReady

log = logging.getLogger(__name__)

RETRY_DELAYS = (60, 300, 900)  # secondes : 1 min, 5 min, 15 min
RECORDING_PAUSE_SECONDS = 120
POLL_SECONDS = 15.0

Handler = Callable[[AIJob, Callable[[str], None]], Awaitable[str | None]]


class AIWorker:
    def __init__(
        self,
        jobs: AIJobRepository,
        handlers: dict[str, Handler],
        *,
        is_recording: Callable[[], bool] = lambda: False,
        scan: Callable[[], object] | None = None,
        on_done: Callable[[AIJob, str | None], Awaitable[None]] | None = None,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self.jobs = jobs
        self.handlers = handlers
        self._is_recording = is_recording
        self._scan = scan
        self._on_done = on_done
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self.current: AIJob | None = None
        self.last_error: str | None = None

    # --- Cycle de vie -------------------------------------------------------------------------

    def recover(self) -> int:
        jobs = self.jobs.recover_interrupted()
        for job in jobs:
            log.warning("Tâche IA %s (%s) interrompue par un redémarrage : remise en attente ou close", job.id, job.kind)
        return len(jobs)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self.recover()
            self._task = asyncio.create_task(self._loop(), name="ai-worker")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        # Une tâche coupée en plein calcul reste « running » : elle sera reprise au prochain démarrage.

    def wake(self) -> None:
        """Nouvelle tâche ou fin d'enregistrement : regarder la file sans attendre le prochain tour."""
        self._wake.set()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # --- Traitement ---------------------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            try:
                worked = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # la boucle ne doit jamais mourir
                log.exception("Worker IA : erreur inattendue (la boucle continue)")
                worked = False
            if worked:
                await asyncio.sleep(0)  # laisse passer les événements Discord entre deux tâches
                continue
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass

    async def run_once(self) -> bool:
        """Traite au plus une tâche. Renvoie ``True`` si une tâche a été prise."""
        if self._is_recording():
            return False
        if self._scan is not None:
            try:
                self._scan()
            except Exception:
                log.exception("Worker IA : recherche de nouvelles tâches impossible")
        job = self.jobs.claim_next()
        if job is None:
            return False
        handler = self.handlers.get(job.kind)
        if handler is None:
            self.jobs.fail(job.id, f"type de tâche inconnu : {job.kind}")
            return True
        self.current = job
        log.info("Tâche IA %s (%s) : essai %d/%d", job.id, job.kind, job.attempts, job.max_attempts)
        try:
            result = await handler(job, lambda text: self.jobs.set_progress(job.id, text))
        except NotReady as exc:
            if exc.retry:
                self.jobs.postpone(job.id, RECORDING_PAUSE_SECONDS, str(exc))
                log.info("Tâche IA %s reportée : %s", job.id, exc)
            else:
                self.jobs.fail(job.id, str(exc))
                log.info("Tâche IA %s abandonnée : %s", job.id, exc)
            return True
        except AIUnavailable as exc:
            self._retry(job, f"moteur d'IA indisponible : {exc}")
            return True
        except AIError as exc:
            self._retry(job, f"réponse de l'IA inutilisable : {exc}")
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Tâche IA %s : erreur inattendue", job.id)
            self._retry(job, f"erreur inattendue ({type(exc).__name__})")
            return True
        finally:
            self.current = None
        self.jobs.complete(job.id, result)
        self.last_error = None
        log.info("Tâche IA %s (%s) terminée", job.id, job.kind)
        if self._on_done is not None:
            try:
                await self._on_done(self.jobs.get(job.id), result)
            except Exception:
                log.exception("Tâche IA %s : suite (envoi du brouillon) impossible", job.id)
        return True

    def _retry(self, job: AIJob, error: str) -> None:
        delay = RETRY_DELAYS[min(job.attempts, len(RETRY_DELAYS)) - 1]
        state = self.jobs.fail(job.id, error, retry_in_seconds=delay)
        self.last_error = error
        log.warning("Tâche IA %s : %s → %s", job.id, error, "nouvel essai dans %d s" % delay if state == "pending" else "échec")

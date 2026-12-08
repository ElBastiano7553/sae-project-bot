"""Créneau de calcul unique pour le modèle local (un seul calcul à la fois sur le CPU).

Le modèle local occupe tout le CPU disponible : deux calculs en parallèle seraient chacun deux fois
plus lents et doubleraient la mémoire du contexte. Le créneau sert à la fois :

* aux demandes interactives (``/ia``), prioritaires : une personne attend la réponse ;
* aux tâches de fond (comptes-rendus), qui reprennent le créneau entre deux morceaux, si bien
  qu'une demande ``/ia`` attend au plus la fin du morceau en cours, jamais tout un compte-rendu.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

INTERACTIVE, BACKGROUND = 0, 1


class InferenceGate:
    def __init__(self) -> None:
        self._busy = False
        self._waiters: list[tuple[int, int, asyncio.Future[None]]] = []
        self._counter = 0

    @property
    def busy(self) -> bool:
        return self._busy

    def queue_position(self, priority: int = INTERACTIVE) -> int:
        """Nombre de calculs avant une nouvelle demande de cette priorité (0 : immédiat)."""
        ahead = sum(1 for p, _, _ in self._waiters if p <= priority)
        return ahead + (1 if self._busy else 0)

    @contextlib.asynccontextmanager
    async def slot(self, priority: int = INTERACTIVE) -> AsyncIterator[None]:
        await self._acquire(priority)
        try:
            yield
        finally:
            self._release()

    async def _acquire(self, priority: int) -> None:
        if not self._busy and not self._waiters:
            self._busy = True
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._counter += 1
        entry = (priority, self._counter, future)
        self._waiters.append(entry)
        self._waiters.sort(key=lambda e: (e[0], e[1]))
        try:
            await future
        except asyncio.CancelledError:
            if entry in self._waiters:
                self._waiters.remove(entry)
            elif future.done() and not future.cancelled():
                self._release()  # le créneau nous avait été donné juste avant l'annulation
            raise

    def _release(self) -> None:
        while self._waiters:
            _, _, future = self._waiters.pop(0)
            if not future.done():
                future.set_result(None)  # le créneau passe directement au suivant (reste occupé)
                return
        self._busy = False

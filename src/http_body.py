"""Lecture bornée d'une réponse HTTP (aiohttp), commune au Google Sheet et à l'API GitLab.

``StreamReader.read(n)`` rend **au plus** n octets, souvent un seul morceau : lire ainsi tronquait les
réponses longues (le classeur de l'équipe, 288 Kio, arrivait coupé ; corrigé en 1.23.0). Ici on lit
jusqu'à la fin, en s'arrêtant dès que la limite est dépassée (l'appelant refuse alors la réponse).
"""

from __future__ import annotations

import aiohttp

CHUNK_BYTES = 64 * 1024


async def read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """Corps complet de la réponse ; au-delà de ``limit`` octets, rend ``limit + 1`` octets au moins."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.content.iter_chunked(CHUNK_BYTES):
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            break
    return b"".join(chunks)

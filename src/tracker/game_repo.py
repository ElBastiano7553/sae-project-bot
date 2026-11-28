"""Lecture du dépôt Git **local** du jeu (``GAME_REPO_PATH``), sans Internet.

Samae lance seulement des commandes Git de lecture (``rev-parse``, ``log``) sur le dossier indiqué,
sans shell, avec un délai maximal et sans jamais contacter de serveur distant (aucun ``fetch`` ni
``pull`` : c'est à l'équipe de mettre son dépôt à jour). ``GIT_OPTIONAL_LOCKS=0`` évite de prendre
le verrou de l'index : la lecture ne gêne pas un ``git commit`` lancé en même temps.

Les commits sont rendus sous la même forme que ceux de l'API GitHub, pour que la suite
(``src/github/repo_sync.commit_item``, ``src/services/repo_sync``) soit commune aux deux sources.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

MAX_COMMITS = 200
TIMEOUT_SECONDS = 20
_FIELD, _RECORD = "\x1f", "\x1e"


class RepoSourceError(Exception):
    """Lecture du dépôt impossible : message en français, destiné à l'équipe."""


class LocalGitRepo:
    def __init__(self, path: Path | str, *, git: str = "git", timeout: float = TIMEOUT_SECONDS) -> None:
        self.path = Path(path)
        self._git_bin = git
        self._timeout = timeout

    @property
    def label(self) -> str:
        return f"local:{self.path.name}"

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
        try:
            return subprocess.run(
                [self._git_bin, "-C", str(self.path), "-c", "core.quotepath=off", *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout, env=env,
                check=False,
            )
        except FileNotFoundError as exc:
            raise RepoSourceError("Git n'est pas installé sur cette machine (commande « git » introuvable).") from exc
        except subprocess.TimeoutExpired as exc:
            raise RepoSourceError(f"Git ne répond pas après {self._timeout:g} s sur {self.path}.") from exc

    def _check(self) -> None:
        if not self.path.is_dir():
            raise RepoSourceError(f"Dépôt du jeu introuvable : {self.path}. Vérifiez GAME_REPO_PATH dans .env.")
        result = self._git("rev-parse", "--is-inside-work-tree")
        if result.returncode != 0 or result.stdout.strip() != "true":
            raise RepoSourceError(f"{self.path} n'est pas un dépôt Git.")

    def _branch(self) -> str:
        result = self._git("rev-parse", "--abbrev-ref", "HEAD")
        branch = result.stdout.strip()
        return branch if result.returncode == 0 and branch and branch != "HEAD" else "(détachée)"

    async def fetch(self, *, since: str | None) -> tuple[str, list[dict], list[dict]]:
        """(branche courante, commits depuis ``since``, [] : pas de pull request en local)."""
        import asyncio

        return await asyncio.to_thread(self.read, since)

    def read(self, since: str | None) -> tuple[str, list[dict], list[dict]]:
        self._check()
        branch = self._branch()
        args = ["log", "HEAD", f"--max-count={MAX_COMMITS}", f"--format=%H{_FIELD}%an{_FIELD}%aI{_FIELD}%cI{_FIELD}%B{_RECORD}"]
        if since:
            args.append(f"--since={since}")
        result = self._git(*args)
        if result.returncode != 0:
            if "does not have any commits" in result.stderr or "unknown revision" in result.stderr:
                return branch, [], []  # dépôt sans aucun commit
            raise RepoSourceError(f"Lecture de l'historique impossible ({result.stderr.strip()[:200] or 'erreur Git'}).")
        commits: list[dict] = []
        for record in result.stdout.split(_RECORD):
            parts = record.strip("\n").split(_FIELD)
            if len(parts) != 5:
                continue
            sha, author, authored, committed, message = parts
            # Les noms de branche (« Merge branch 'feat-002-inventaire' ») citent les éléments en minuscules.
            text = message.strip()
            commits.append({
                "sha": sha.strip(), "html_url": None, "author": {"login": author},
                "commit": {"message": f"{text}\n\n{text.upper()}" if text != text.upper() else text,
                           "author": {"name": author, "date": _utc(authored)}, "committer": {"date": _utc(committed)}},
            })
        return branch, commits, []


def _utc(value: str) -> str:
    """Date Git ISO 8601 avec fuseau → ISO 8601 UTC (``2026-11-27T10:00:00Z``), comparable aux curseurs."""
    import datetime as dt

    try:
        moment = dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return value.strip()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

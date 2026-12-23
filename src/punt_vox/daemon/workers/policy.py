"""Restrict worker edits to worktrees of explicitly configured repositories."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.config_field_store import ConfigFieldStore
from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.allowlist import RepoAllowlist
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

if TYPE_CHECKING:
    from punt_vox.daemon.repo_spellings import RepoSpellings
    from punt_vox.daemon.workers.model import WorkerRecord

logger = logging.getLogger(__name__)


@final
class WorkerRepoPolicy:
    """Resolve top levels before comparing against the durable allowlist.

    The policy also owns the git worktree commands, so a worker's checkout
    is made and unmade only under the same repository rules that admit it.
    """

    __slots__ = ("_allowlist", "_worktrees")
    _allowlist: RepoAllowlist
    _worktrees: WorkerWorktrees

    def __new__(cls, config: ConfigFieldStore) -> Self:
        """Bind the durable policy source and the git worktree commands."""
        self = super().__new__(cls)
        self._allowlist = RepoAllowlist(config)
        self._worktrees = WorkerWorktrees()
        return self

    def repos(self) -> tuple[str, ...]:
        """Return the allowlisted repository paths, sorted for a stable prompt."""
        return tuple(sorted(str(path) for path in self._allowlist.paths()))

    @staticmethod
    def _top_level(path: Path) -> Path:
        """Return the git top level containing *path*, or raise ``ValueError``."""
        try:
            result = subprocess.run(
                ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                check=True,
                capture_output=True,
                text=True,
                timeout=WorkerDeadlines.RESOLVE,
            )
        except FileNotFoundError as exc:
            raise ValueError("git is not installed on the daemon host") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"git timed out reading {path}") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip()
            logger.warning("git rev-parse failed for %s: %s", path, detail)
            raise ValueError(f"not a git repository top level: {path}") from exc
        return Path(result.stdout.strip()).resolve()

    def allow(self, project: str) -> tuple[str, ...]:
        """Add a repository top level to the allowlist and return the new list.

        Raises:
            ValueError: If *project* is not a directory, not inside a git
                repository, or not that repository's top level.
        """
        path = RepoAllowlist.entry(project)
        if not path.is_dir():
            raise ValueError(f"not a directory: {path}")
        if self._top_level(path) != path:
            raise ValueError(f"not a git repository top level: {path}")
        return self._allowlist.edit(lambda allowed: allowed | {path})

    def disallow(self, named: RepoSpellings) -> tuple[str, ...]:
        """Remove the entry *named* names; lenient, unlike allow.

        Raises:
            ValueError: If no stored entry is named.
        """
        return self._allowlist.remove(named)

    def resolve(self, project: str) -> Path:
        """Refuse subdirectories, unlisted repositories and malformed policy."""
        allowed = self._allowlist.paths()
        path = Path(project).expanduser()
        if not path.is_absolute():
            raise ValueError("Worker project must be an absolute path")
        path = path.resolve(strict=True)
        if path not in allowed:
            raise ValueError(
                f"Worker project is not allowlisted in worker_repos: {path}"
            )
        if self._top_level(path) != path:
            raise ValueError("Worker project must be a repository top level")
        return path

    def create(self, project: Path, worktree: Path, branch: str) -> None:
        """Keep the source checkout untouched and retain the new branch.

        Raises:
            ValueError: If ``git worktree add`` outlives its deadline or fails;
                the message carries git's reason with every path scrubbed.
        """
        self._worktrees.create(project, worktree, branch)

    def discard_recorded(
        self, record: WorkerRecord, *, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> WorkerRecord:
        """Discard a worker's worktree and note the outcome on its record."""
        return self._worktrees.discard_recorded(record, mode=mode)

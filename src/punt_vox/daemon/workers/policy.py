"""Restrict worker edits to worktrees of explicitly configured repositories."""

from __future__ import annotations

import ast
import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.core.types.config_field_store import ConfigFieldStore
from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.repo_spellings import RepoSpellings
    from punt_vox.daemon.workers.model import WorkerRecord

__all__ = ["RepoAllowlist", "WorkerRepoPolicy"]

logger = logging.getLogger(__name__)

_FIELD = "worker_repos"
_SHAPE = "worker_repos must be a list of repository paths"


@final
class RepoAllowlist:
    """Read and write ``worker_repos`` as resolved paths, never raw text."""

    __slots__ = ("_config",)
    _config: ConfigFieldStore

    def __new__(cls, config: ConfigFieldStore) -> Self:
        """Bind the durable config the daemon owns."""
        self = super().__new__(cls)
        self._config = config
        return self

    def paths(self) -> set[Path]:
        """Return the allowlisted paths, resolved.

        The read is strict: a policy file that cannot be read is a fault,
        never an empty policy.

        Raises:
            ValueError: If the field is not a Python list literal of strings.
            OSError: If the config file exists but cannot be read.
            UnicodeDecodeError: If the config file is not UTF-8.
        """
        return {
            self.entry(p)
            for p in self._parse(self._config.read_field(_FIELD, strict=True))
        }

    def edit(self, change: Callable[[set[Path]], set[Path]]) -> tuple[str, ...]:
        """Replace the allowlist with ``change(current)`` under the file's lock.

        One locked read-modify-write: a writer that lands between the read
        and the write waits, so no entry is lost. Every stored entry is
        validated. Returns the stored paths, sorted.

        Raises:
            ValueError: If a stored entry is invalid or *change* refuses.
            OSError: If the file cannot be read or written, or has no closing
                fence to hold the field; a handler faults instead of blaming
                the client.
            UnicodeDecodeError: If the config file is not UTF-8.
        """

        def changed(entries: list[str]) -> list[str]:
            current = {self.entry(e) for e in entries}
            return sorted(str(path) for path in change(current))

        return self._rewrite(changed)

    def remove(self, named: RepoSpellings) -> tuple[str, ...]:
        """Drop every stored entry *named* names and return the rest, in order.

        Lenient on purpose, unlike :meth:`edit`: a stored entry that does
        not validate is matched by its text, so an operator can delete a
        hand-edited entry that would otherwise block every strict read.
        Every spelling is matched in the same locked update.

        Raises:
            ValueError: If no stored entry is named, or the field is not a
                list of strings.
            OSError: If the file cannot be read or written, or has no closing
                fence.
            UnicodeDecodeError: If the config file is not UTF-8.
        """

        def dropped(entries: list[str]) -> list[str]:
            remaining = [e for e in entries if not named.names(e)]
            if len(remaining) == len(entries):
                raise ValueError(f"not allowlisted: {named.resolved}")
            return remaining

        return self._rewrite(dropped)

    def _rewrite(self, change: Callable[[list[str]], list[str]]) -> tuple[str, ...]:
        """Store ``change(stored entries)`` in one locked read-modify-write.

        A malformed config file is refused with an ``OSError``, never
        rebuilt around this field.
        """
        written: tuple[str, ...] = ()

        def transform(raw: str | None) -> str:
            nonlocal written
            written = tuple(change(self._parse(raw)))
            return self._literal(written)

        # A checked write never rebuilds a malformed file around this field;
        # the policy itself has no precondition, so the check is a no-op.
        self._config.update_field(_FIELD, transform, check=lambda _fields: None)
        return written

    @staticmethod
    def _parse(raw: str | None) -> list[str]:
        """Return the stored strings of *raw*, an absent field reading as empty.

        Raises:
            ValueError: If *raw* is not a Python list literal of strings.
        """
        try:
            repos: object = ast.literal_eval(raw or "[]")
        except (ValueError, SyntaxError) as exc:
            raise ValueError(_SHAPE) from exc
        if not isinstance(repos, list):
            raise ValueError(_SHAPE)
        items = cast("list[object]", repos)
        if not all(isinstance(p, str) for p in items):
            raise ValueError(_SHAPE)
        return [str(p) for p in items]

    @staticmethod
    def entry(raw: str) -> Path:
        """Resolve one entry, refusing a blank, relative or root path by name.

        Raises:
            ValueError: If *raw* is blank after strip, holds a double quote,
                is relative after expanduser, or resolves to the filesystem root.
        """
        if not raw.strip():
            raise ValueError(f"worker_repos entry blank: {raw!r}")
        if '"' in raw:
            raise ValueError(f"worker_repos entry has a double quote: {raw!r}")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            raise ValueError(f"worker_repos entry not absolute: {raw!r}")
        path = path.resolve()
        if path.parent == path:
            raise ValueError(f"worker_repos entry the filesystem root: {raw!r}")
        return path

    @staticmethod
    def _literal(repos: tuple[str, ...]) -> str:
        """Render *repos* as single-quoted Python literals.

        The stored text never holds a double quote (the frontmatter refuses
        one) and ``literal_eval`` reads an apostrophe back unchanged.
        """
        quoted = (
            "'" + repo.replace("\\", "\\\\").replace("'", "\\'") + "'" for repo in repos
        )
        return "[" + ", ".join(quoted) + "]"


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

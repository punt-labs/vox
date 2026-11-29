"""Effective per-repo enablement state and personal-scope target guard.

One authoritative resolver (:class:`EnablementState`) reads the four
enablement markers from the git root and returns the effective state plus
the deciding file (``tool-enable-disable.md`` § 2.7 / TED-24). Every
consumer -- hooks, MCP tools, ``vox status``, and ``vox doctor`` -- calls
this resolver rather than re-deriving state.

:class:`PersonalTargetGuard` enforces the personal-scope safety contract
(§ 2.3 / TED-8): before any ``--scope local`` write or removal, every
target path and its resolved target must stay inside the repo, be ignored
by git, and not be tracked.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self, final

from punt_vox.gitignore_entry import VoxGitignore
from punt_vox.rooted_git import RootedGit

__all__ = [
    "EffectiveEnablement",
    "EnablementScope",
    "EnablementState",
    "EnablementStatus",
    "PersonalTargetGuard",
]

type EnablementScope = Literal["project", "local"]
type EnablementStatus = Literal[
    "enabled_project",
    "enabled_local",
    "disabled_local",
    "opted_out",
    "dormant",
    "absent",
]

_SHARED_DIR = Path(".punt-labs") / "vox"
# ``ls-files`` reads its arguments as pathspecs, where ``[1]`` and ``*`` are
# patterns: ``app[1]`` would match a tracked ``app1``.  The option makes git
# match each path character for character.
_LS_FILES = ("--literal-pathspecs", "ls-files")
_LOCAL_DIR = Path(".punt-labs") / "local" / "vox"


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find a git repo root."""
    path = (start or Path.cwd()).resolve()
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


@dataclass(frozen=True, slots=True)
class EffectiveEnablement:
    """Result of evaluating vox's enablement markers in one repository."""

    on: bool
    status: EnablementStatus
    deciding_file: Path | None
    shared_guide_loads: bool = False


@final
class EnablementState:
    """Resolve vox's effective enablement state from a repository's markers."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create an enablement state resolver."""
        return super().__new__(cls)

    @classmethod
    def resolve(cls, repo_root: Path) -> EffectiveEnablement:
        """Evaluate the four enablement markers under *repo_root*.

        Precedence (TED-24):
        1. ``.punt-labs/vox/opt-out`` -> off (``opted_out``)
        2. ``.punt-labs/local/vox/disabled`` -> off (``disabled_local``)
        3. ``.punt-labs/vox/enabled`` -> on (``enabled_project``)
        4. ``.punt-labs/local/vox/enabled`` -> on (``enabled_local``)
        5. ``.punt-labs/vox/`` directory present -> off (``dormant``)
        6. Otherwise -> off (``absent``)
        """
        shared_dir = repo_root / _SHARED_DIR
        local_dir = repo_root / _LOCAL_DIR
        shared_enabled = shared_dir / "enabled"
        # Each row: marker, effective state, status, whether the shared guide loads.
        precedence: tuple[tuple[Path, bool, EnablementStatus, bool], ...] = (
            (shared_dir / "opt-out", False, "opted_out", False),
            (
                local_dir / "disabled",
                False,
                "disabled_local",
                cls._is_regular_file(shared_enabled),
            ),
            (shared_enabled, True, "enabled_project", True),
            (local_dir / "enabled", True, "enabled_local", False),
        )
        for marker, on, status, shared_guide_loads in precedence:
            if cls._is_regular_file(marker):
                return EffectiveEnablement(
                    on=on,
                    status=status,
                    deciding_file=marker,
                    shared_guide_loads=shared_guide_loads,
                )
        return EffectiveEnablement(
            on=False,
            status="dormant" if cls._is_dir(shared_dir) else "absent",
            deciding_file=None,
        )

    @staticmethod
    def _is_regular_file(path: Path) -> bool:
        """Return whether *path* is an existing regular file; a symlink is absent."""
        try:
            return path.is_file() and not path.is_symlink()
        except OSError:
            return False

    @staticmethod
    def _is_dir(path: Path) -> bool:
        """Return whether *path* is an existing directory; unreadable is absent."""
        try:
            return path.is_dir()
        except OSError:
            return False

    @classmethod
    def resolve_cwd(cls, start: Path | None = None) -> EffectiveEnablement | None:
        """Resolve effective enablement for the git repo enclosing *start*.

        Returns ``None`` when *start* (default: cwd) is outside a git repo.
        """
        root = find_repo_root(start)
        if root is None:
            return None
        return cls.resolve(root)

    @classmethod
    def enabled_config_dir(cls, start: Path | None = None) -> Path | None:
        """Return ``<repo>/.punt-labs/vox`` if *start* is in an enabled repo."""
        root = find_repo_root(start)
        if root is not None and cls.resolve(root).on:
            return root / _SHARED_DIR
        return None


@final
class PersonalTargetGuard:
    """Confirm every personal-scope target is ignored and untracked before touching it.

    Checks both the literal path and its symlink-resolved target against
    ``git check-ignore`` and ``git ls-files`` so a symlinked ``CLAUDE.local.md``
    pointing at ``CLAUDE.md`` (or outside the repository) is refused before any
    write or removal happens (TED-8).
    """

    __slots__ = ("_git",)
    _git: RootedGit

    def __new__(cls, repo_root: Path) -> Self:
        """Bind *repo_root* for git ignore and tracking checks."""
        self = super().__new__(cls)
        self._git = RootedGit(repo_root)
        return self

    def verify(self, *targets: Path) -> None:
        """Raise ``ValueError`` unless every target is safe for personal state.

        Raises:
            ValueError: If a target resolves outside the repository, is
                tracked in the git index, or is not ignored and cannot be made
                so.  When git cannot read the repository the error is a
                :class:`~punt_vox.rooted_git.GitError` carrying git's message.
        """
        for target in targets:
            self._verify_one(target)

    def _verify_one(self, target: Path) -> None:
        """Validate one path and its resolved target."""
        root = self._git.root
        resolved = target.resolve()
        if not resolved.is_relative_to(root):
            msg = (
                f"refusing personal-scope write to {target}: "
                f"resolves outside repository ({resolved})"
            )
            raise ValueError(msg)

        # Check both the logical path under the repo and the resolved target so a
        # symlink from an ignored name to a tracked file (e.g. CLAUDE.local.md ->
        # CLAUDE.md) is caught on the resolved path.  The dict keeps the order
        # and drops the second path when the two are the same.
        candidates = dict.fromkeys(
            path.relative_to(root)
            for path in (root / target, resolved)
            if path.is_relative_to(root)
        )
        for rel in candidates:
            if fault := self._fault(rel):
                msg = f"refusing personal-scope operation on {target}: {rel} {fault}"
                raise ValueError(msg)

    def _fault(self, rel: Path) -> str:
        """Return why *rel* is unsafe for personal state, or ``""`` when it is safe."""
        if self._tracks(rel):
            return "is tracked in git"
        if not self._is_rel_ignored(rel):
            # The repo's shared rules do not cover it; ignore it locally instead.
            self._add_local_exclude_rules()
        return "" if self._is_rel_ignored(rel) else "is not gitignored"

    def _tracks(self, rel: Path) -> bool:
        """Return whether repo-relative *rel* is in the git index."""
        return self._git.says(*_LS_FILES, "--error-unmatch", "--", self._own(rel))

    def _own(self, rel: Path) -> str:
        """Return *rel* for a git question, refusing a path in a nested repository.

        A submodule, or any repository checked out below the root, has its own
        index and its own ignore rules.  The root's index holds at most one
        entry for it, never its files, and the root's rules do not govern it,
        so nothing this repository answers about such a path is true.  A
        repository's top carries a ``.git`` entry; one at or above the path
        and below the root marks the path as someone else's.

        Raises:
            ValueError: The path is inside another repository.
        """
        root = self._git.root
        for inner in (rel, *rel.parents[:-1]):
            if (root / inner / ".git").exists():
                msg = (
                    f"{root / rel} is inside another repository ({root / inner}); "
                    f"{root} cannot answer for it"
                )
                raise ValueError(msg)
        return str(rel)

    def _is_rel_ignored(self, rel: Path) -> bool:
        """Return whether an ignore rule covers repo-relative *rel*.

        ``--no-index`` asks about the rules alone.  Without it git first
        matches the path against the index as a pattern, so ``app[1]/x`` beside
        a tracked ``app1/x`` is taken for that tracked file and reported as
        not ignored whatever the rules say.  ``check-ignore`` rejects
        ``--literal-pathspecs``; whether a path is tracked is a separate
        question, asked of ``ls-files`` with that option.

        Rules alone would also vouch for a path inside a submodule, which the
        indexed form refuses; :meth:`_own` refuses it first.
        """
        return self._git.says("check-ignore", "-q", "--no-index", "--", self._own(rel))

    def _add_local_exclude_rules(self) -> None:
        """Add the personal-state rules ``<git-dir>/info/exclude`` lacks.

        The write takes the file's sibling lock, as the ``.gitignore`` write
        does, so a rule another writer adds meanwhile is not lost, and the
        file is only ever touched as a regular file at its own path.

        Raises:
            ValueError: The rules cannot be added: the file is a symlink, is
                not UTF-8 text, or cannot be read, locked or replaced.  The
                message names the file and the reason.
            TimeoutError: Another process holds the file's lock; retry.
        """
        raw = self._git.output("rev-parse", "--git-path", "info/exclude").strip()
        exclude = self._git.root / raw
        try:
            VoxGitignore.for_exclude(exclude).ensure()
        except TimeoutError:
            raise
        except UnicodeDecodeError as exc:
            msg = f"cannot add ignore rules: {exc.reason}"
            raise ValueError(msg) from exc
        except (OSError, ValueError) as exc:
            msg = f"cannot add ignore rules to {exclude}: {exc}"
            raise ValueError(msg) from exc

    @staticmethod
    def _located(path: Path) -> Path:
        """Return *path* with its directory resolved and its last name kept.

        The directory is resolved, as the root was, so a caller that came
        through a link is still inside.  The last component is not: a link
        named ``vox.local.md`` is judged under its own name, as git judges it.
        """
        return path.parent.resolve() / path.name

    def is_ignored(self, target: Path) -> bool:
        """Return whether *target* inside the repo is currently ignored by git.

        A target outside the repository is not ignored by it.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        root = self._git.root
        located = self._located(target)
        if not located.is_relative_to(root):
            return False
        return self._is_rel_ignored(located.relative_to(root))

    def is_tracked(self, target: Path) -> bool:
        """Return whether *target* inside the repo is in the git index.

        A target outside the repository is not tracked by it.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        located = self._located(target)
        if not located.is_relative_to(self._git.root):
            return False
        return self._tracks(located.relative_to(self._git.root))

    def verify_dir_untracked(self, target_dir: Path) -> None:
        """Raise ``ValueError`` if any file under *target_dir* is tracked in git.

        Raises:
            ValueError: The directory is outside the repository or holds a
                tracked file.  When git cannot list the directory the error is
                a :class:`~punt_vox.rooted_git.GitError`: an unreadable
                repository is never taken to hold no tracked files.
        """
        located = self._located(target_dir)
        if not located.is_relative_to(self._git.root):
            msg = f"refusing to purge directory outside repo: {target_dir}"
            raise ValueError(msg)
        rel = located.relative_to(self._git.root)
        if self._git.output(*_LS_FILES, "--", self._own(rel)).strip():
            msg = (
                f"refusing personal-scope purge of {target_dir}: "
                f"contains git-tracked file(s)"
            )
            raise ValueError(msg)

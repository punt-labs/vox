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

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self, final

from punt_vox.atomic_file import AtomicFile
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
_LOCAL_DIR = Path(".punt-labs") / "local" / "vox"
_LOCAL_EXCLUDE_RULES = (
    ".punt-labs/**/*.local.*",
    ".punt-labs/local/",
    "CLAUDE.local.md",
    ".claude/settings.local.json",
    ".*.punt-import.lock",
)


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
        if self._git.says("ls-files", "--error-unmatch", "--", str(rel)):
            return "is tracked in git"
        if not self._is_rel_ignored(rel):
            # The repo's shared rules do not cover it; ignore it locally instead.
            self._append_exclude_rules(self._local_exclude())
        return "" if self._is_rel_ignored(rel) else "is not gitignored"

    def _is_rel_ignored(self, rel: Path) -> bool:
        """Return whether repo-relative *rel* is ignored by git."""
        return self._git.says("check-ignore", "-q", "--", str(rel))

    @staticmethod
    def _append_exclude_rules(exclude: Path) -> None:
        """Append the personal-state rules *exclude* does not list yet.

        Raises:
            ValueError: The file is not UTF-8 text, so vox will not edit it.
        """
        file = AtomicFile(exclude)
        try:
            existing = file.read()
        except UnicodeDecodeError as exc:
            msg = f"cannot add ignore rules: {file.path} is not valid UTF-8 ({exc})"
            raise ValueError(msg) from exc
        listed = {
            line.removesuffix("\r").rstrip(" ").removeprefix("/")
            for line in existing.splitlines()
        }
        missing = [rule for rule in _LOCAL_EXCLUDE_RULES if rule not in listed]
        if missing:
            # Finish an unterminated last line so no rule fuses onto it.
            ending = "" if not existing or existing.endswith("\n") else "\n"
            file.replace(f"{existing}{ending}{'\n'.join(missing)}\n")

    def _local_exclude(self) -> Path:
        """Return the repository's ``info/exclude``, created if it was missing.

        Raises:
            ValueError: The file is a symlink, so vox will not edit it.
        """
        raw = self._git.output("rev-parse", "--git-path", "info/exclude").strip()
        exclude = self._git.root / raw
        if exclude.is_symlink():
            msg = f"cannot add ignore rules: {exclude} is a symlink; vox won't edit it"
            raise ValueError(msg)
        # Create a missing file as git would, so the umask decides its mode; the
        # atomic rewrite then keeps whatever mode the file has.  An existing
        # file is opened and left exactly as it is.
        exclude.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(exclude, os.O_CREAT | os.O_WRONLY, 0o666))
        return exclude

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
        if self._git.output("ls-files", "--", str(rel)).strip():
            msg = (
                f"refusing personal-scope purge of {target_dir}: "
                f"contains git-tracked file(s)"
            )
            raise ValueError(msg)

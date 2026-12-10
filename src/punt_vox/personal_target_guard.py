"""Refuse a personal-scope write or removal that git would see.

:class:`PersonalTargetGuard` enforces the personal-scope safety contract
(``tool-enable-disable.md`` § 2.3 / TED-8): before any ``--scope local`` write
or removal, every target path and its resolved target must stay inside the
repository, be ignored by git, and not be tracked.  A directory to be purged
must hold no tracked file and no other repository.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import TYPE_CHECKING, Self, final

from punt_vox.gitignore_entry import VoxGitignore
from punt_vox.rooted_git import RootedGit
from punt_vox.seed_notices import SeedNotices

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

__all__ = ["PersonalTargetGuard"]

logger = logging.getLogger(__name__)

# ``ls-files`` reads its arguments as pathspecs, where ``[1]`` and ``*`` are
# patterns: ``app[1]`` would match a tracked ``app1``.  The option makes git
# match each path character for character.
_LS_FILES = ("--literal-pathspecs", "ls-files")

# Where the disk ignores case, git records it here; one file then answers to
# every spelling that differs only in case or normal form.
_IGNORECASE = ("config", "--type=bool", "--get", "core.ignorecase")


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

    @staticmethod
    def _folded(name: str) -> str:
        """Return *name* in one case and normal form, as a folding disk compares it."""
        return unicodedata.normalize(
            "NFC", unicodedata.normalize("NFC", name).casefold()
        )

    def _fault(self, rel: Path) -> str:
        """Return why *rel* is unsafe for personal state, or ``""`` when it is safe."""
        if self._tracks(rel):
            return "is tracked in git"
        if not self._is_rel_ignored(rel):
            # The repo's shared rules do not cover it; add the personal-state
            # baseline locally.
            self._add_local_exclude_rules(VoxGitignore.for_exclude)
        return "" if self._is_rel_ignored(rel) else "is not gitignored"

    def cover_locks(self, *locks: Path) -> None:
        """Ignore each sibling lock a writer takes beside a verified target.

        The writer names its lock; a file written without one has none to
        cover.  The target is safe whatever happens here: an uncovered lock is
        clutter in ``git status``, not personal state in a commit.  So a lock
        that stays uncovered, because the rule cannot be added or because a
        rule that outranks it re-includes the lock, is reported, never refused.
        """
        root = self._git.root
        for lock in locks:
            located = self._located(lock)
            if located.is_relative_to(root):
                self._cover_lock(located.relative_to(root))

    def _cover_lock(self, lock: Path) -> None:
        """Add the lock rule unless *lock* is ignored; report it if it stays not."""
        if self._is_rel_ignored(lock):
            return
        try:
            self._add_local_exclude_rules(VoxGitignore.locks_for_exclude)
        except (TimeoutError, ValueError) as exc:
            self._report_uncovered(lock, str(exc))
            return
        if not self._is_rel_ignored(lock):
            self._report_uncovered(lock, self._reincluded_by(lock))

    def _reincluded_by(self, lock: Path) -> str:
        """Say which rule keeps *lock* from being ignored, as git reports it."""
        answer = self._git.reply(
            "check-ignore", "-v", "-n", "--no-index", "--", self._own(lock)
        )
        source = answer.partition("\t")[0]
        if source.strip(":"):
            return f"{source} re-includes it"
        return "an ignore rule that outranks info/exclude re-includes it"

    @staticmethod
    def _report_uncovered(lock: Path, reason: str) -> None:
        """Log that *lock* stays uncovered and hand it to a collecting caller."""
        notice = f"{lock} is not gitignored and cannot be: {reason}"
        logger.warning("%s", notice)
        SeedNotices.report(notice)

    def _tracks(self, rel: Path) -> bool:
        """Return whether repo-relative *rel* is in the git index.

        Git matches index paths by their exact spelling.  Where the disk
        ignores case, ``notes.MD`` and ``.Punt-Labs/x`` open the tracked
        ``notes.md`` and ``.punt-labs/x``, so every component is compared
        folded.  Git's own ``icase`` pathspec folds ASCII only; the disk folds
        every letter and the normal form too.
        """
        own = self._own(rel)
        if self._ignores_case():
            return self._folded(own) in self._folded_index()
        return self._git.says(*_LS_FILES, "--error-unmatch", "--", own)

    def _holds_tracked(self, rel: Path) -> bool:
        """Return whether the index holds *rel* or anything below it."""
        own = self._own(rel)
        if self._ignores_case():
            index = self._folded_index()
            if not rel.parts:
                # Index paths carry no ``./`` prefix: the root holds them all.
                return bool(index)
            key = self._folded(own)
            return any(entry == key or entry.startswith(f"{key}/") for entry in index)
        return bool(self._git.output(*_LS_FILES, "--", own).strip())

    def _ignores_case(self) -> bool:
        """Return whether git says this repository's disk ignores case."""
        return self._git.reply(*_IGNORECASE).strip() == "true"

    def _folded_index(self) -> frozenset[str]:
        """Return every index path, folded as :meth:`_folded` folds a name."""
        listing = self._git.output("ls-files", "-z")
        return frozenset(self._folded(path) for path in listing.split("\0") if path)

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
            # The root's own ``.git`` is this repository, not a nested one.
            if inner.parts and (root / inner / ".git").exists():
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

    def _add_local_exclude_rules(self, writer: Callable[[Path], VoxGitignore]) -> None:
        """Add the rules *writer* carries that ``<git-dir>/info/exclude`` lacks.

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
            writer(exclude).ensure()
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
        """Raise ``ValueError`` if *target_dir* holds anything git or a user owns.

        Raises:
            ValueError: The directory is outside the repository, holds a
                tracked file, or holds another repository at any depth.  When
                git cannot list the directory the error is a
                :class:`~punt_vox.rooted_git.GitError`: an unreadable
                repository is never taken to hold no tracked files.
        """
        located = self._located(target_dir)
        if not located.is_relative_to(self._git.root):
            msg = f"refusing to purge directory outside repo: {target_dir}"
            raise ValueError(msg)
        rel = located.relative_to(self._git.root)
        if self._holds_tracked(rel):
            msg = (
                f"refusing personal-scope purge of {target_dir}: "
                f"contains git-tracked file(s)"
            )
            raise ValueError(msg)
        self._refuse_nested_repository(located, target_dir)

    def _refuse_nested_repository(self, located: Path, target_dir: Path) -> None:
        """Raise ``ValueError`` if a ``.git`` entry lies anywhere below *located*.

        This repository's index lists nothing of a repository checked out
        below the directory, so ``ls-files`` cannot see its files, and a
        purge would delete them with their history.  A ``.git`` file marks a
        submodule or a linked worktree as surely as a ``.git`` directory.  A
        subdirectory that cannot be read could hold one, so it is refused too,
        before the purge changes anything.
        """
        refusal = f"refusing personal-scope purge of {target_dir}"
        own_git = self._git.root / ".git"
        try:
            for top in self._git_holders(located):
                if top / ".git" != own_git:
                    msg = f"{refusal}: {top} is another repository"
                    raise ValueError(msg)
        except OSError as exc:
            msg = f"{refusal}: cannot read {exc}"
            raise ValueError(msg) from exc

    @staticmethod
    def _git_holders(located: Path) -> Iterator[Path]:
        """Yield each directory at or below *located* that holds a ``.git`` entry.

        A ``.git`` directory is not searched itself.

        Raises:
            OSError: A directory cannot be read, so what it holds is unknown.
        """
        for top, dirs, files in located.walk(on_error=PersonalTargetGuard._reraise):
            if ".git" in dirs or ".git" in files:
                yield top
            dirs[:] = [name for name in dirs if name != ".git"]

    @staticmethod
    def _reraise(exc: OSError) -> None:
        """Raise *exc*; ``Path.walk`` would otherwise skip what it cannot read."""
        raise exc

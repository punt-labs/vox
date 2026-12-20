"""Refuse a personal-scope write or removal that git would see.

:class:`PersonalTargetGuard` enforces the personal-scope safety contract
(``tool-enable-disable.md`` § 2.3 / TED-8): before any ``--scope local`` write
or removal, every target path and its resolved target must stay inside the
repository, be ignored by git, and not be tracked.  A directory to be purged
must hold no tracked file and no other repository.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.path_containment import Containment
from punt_vox.core.rooted_git import RootedGit
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.tracked_paths import TrackedPaths, TrackedSpellingError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = ["PersonalTargetGuard"]

logger = logging.getLogger(__name__)

# Personal ignore rules go in git's own exclude file, never in .gitignore.
_EXCLUDE = "info/exclude"


@final
class PersonalTargetGuard:
    """Confirm every personal-scope target is ignored and untracked before touching it.

    Checks both the literal path and its symlink-resolved target against
    ``git check-ignore`` and ``git ls-files`` so a symlinked ``CLAUDE.local.md``
    pointing at ``CLAUDE.md`` (or outside the repository) is refused before any
    write or removal happens (TED-8).
    """

    __slots__ = ("_git", "_snapshot")
    _git: RootedGit
    # None until the first question about tracked paths: listing the index is
    # a git run that a guard asked only about ignore rules never needs.
    _snapshot: TrackedPaths | None

    def __new__(cls, repo_root: Path) -> Self:
        """Bind *repo_root* for git ignore and tracking checks."""
        self = super().__new__(cls)
        self._git = RootedGit(repo_root)
        self._snapshot = None
        return self

    @property
    def _index(self) -> TrackedPaths:
        """Return the repository's index, read on the first question and kept.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        if self._snapshot is None:
            self._snapshot = TrackedPaths(self._git)
        return self._snapshot

    def verify(self, *targets: Path, afresh: bool = False) -> None:
        """Raise ``ValueError`` unless every target is safe for personal state.

        With *afresh* the index is read again, not taken as it was first read:
        for a check made under a lock, after a wait during which another process
        may have staged a file the earlier check saw untracked.

        Every target is checked for what no rule can fix before any rule is
        added, and rules added for a target that stays exposed are taken back,
        so a refusal leaves ``info/exclude`` as it was.

        Raises:
            ValueError: If a target resolves outside the repository, is
                tracked in the git index, or is not ignored and cannot be made
                so.  When git cannot read the repository the error is a
                :class:`~punt_vox.core.rooted_git.GitError` carrying git's message.
        """
        self._snapshot = None if afresh else self._snapshot
        if not (exposed := self._exposed(targets)):
            return
        writer = self._add_local_exclude_rules(VoxGitignore.for_exclude)
        try:
            if still := self._exposed(exposed):
                msg = (
                    f"refusing personal-scope operation on {still[0]}: "
                    "it is not gitignored"
                )
                raise ValueError(msg)
        except BaseException:
            # Whatever ends the run here -- a target that stays exposed, or a
            # git that cannot answer -- the run refuses, so its rules go too.
            writer.withdraw()
            raise

    def refuse_unfixable(self, *targets: Path) -> None:
        """Raise ``ValueError`` for what :meth:`verify` would refuse; write nothing.

        That is a target that is tracked, resolves outside the repository, or
        stays exposed after the standard rules are added to ``info/exclude``,
        which a rule in a file that outranks it (a ``.gitignore`` negation)
        decides. The index is read afresh.
        """
        self._snapshot = TrackedPaths(self._git)
        for target in targets:
            for rel in self._candidates(target):
                if not self._is_rel_ignored(rel) and self._is_reincluded(rel):
                    msg = (
                        f"refusing personal-scope operation on {target}: a rule "
                        "that outranks info/exclude re-includes it"
                    )
                    raise ValueError(msg)

    def _is_reincluded(self, rel: Path) -> bool:
        """Return whether a negation in a file outranking ``info/exclude`` wins.

        Adding a rule to ``info/exclude`` cannot ignore such a path, as a
        negation in the repository's own ``.gitignore`` files takes precedence.
        """
        answer = self._git.reply(
            "check-ignore", "-v", "-n", "--no-index", "--", self._own(rel)
        )
        head = answer.partition("\t")[0]
        source, _, rest = head.partition(":")
        pattern = rest.partition(":")[2]
        if not source or not pattern.startswith("!"):
            return False
        origin = Path(source)
        located = origin if origin.is_absolute() else self._git.root / origin
        root = self._git.root.resolve()
        resolved = located.resolve()
        return (
            resolved.is_relative_to(root) and resolved != self.exclude_file().resolve()
        )

    def _exposed(self, targets: tuple[Path, ...]) -> tuple[Path, ...]:
        """Return the targets no ignore rule covers, refusing one none can fix."""
        return tuple(
            target
            for target in targets
            if not all(map(self._is_rel_ignored, self._candidates(target)))
        )

    def _candidates(self, target: Path) -> tuple[Path, ...]:
        """Return *target*'s repo-relative paths, refusing one no rule can fix."""
        root = self._git.root
        resolved = target.resolve()
        contained = Containment(root)
        if not contained.holds(resolved):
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
            contained.relative(path)
            for path in (root / target, resolved)
            if contained.holds(path)
        )
        for rel in candidates:
            if spellings := self._index.matches(self._own(rel)):
                msg = (
                    f"refusing personal-scope operation on {target}: {rel} "
                    f"is tracked in git as {self._listed(spellings)}"
                )
                raise ValueError(msg)
        return tuple(candidates)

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
        question, answered by :class:`~punt_vox.core.tracked_paths.TrackedPaths`.

        Rules alone would also vouch for a path inside a submodule, which the
        indexed form refuses; :meth:`_own` refuses it first.
        """
        return self._git.says("check-ignore", "-q", "--no-index", "--", self._own(rel))

    def exclude_file(self) -> Path:
        """Return git's ``info/exclude``, the file personal ignore rules go in.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        return self._git.git_path(_EXCLUDE)

    def _add_local_exclude_rules(
        self, writer: Callable[[Path, Path], VoxGitignore]
    ) -> VoxGitignore:
        """Add the rules *writer* carries that ``<git-dir>/info/exclude`` lacks.

        Return the writer, which can take the rules back.

        The write takes the file's sibling lock, as the ``.gitignore`` write
        does, so a rule another writer adds meanwhile is not lost, and the
        file is only ever touched as a regular file at its own path.

        Raises:
            ValueError: The rules cannot be added: the file is a symlink, is
                not UTF-8 text, or cannot be read, locked or replaced.  The
                message names the file and the reason.
            TimeoutError: Another process holds the file's lock; retry.
        """
        exclude = self._git.git_path(_EXCLUDE)
        rules = writer(exclude, self._git.root)
        try:
            rules.ensure()
        except TimeoutError:
            raise
        except UnicodeDecodeError as exc:
            msg = f"cannot add ignore rules: {exc.reason}"
            raise ValueError(msg) from exc
        except (OSError, ValueError) as exc:
            msg = f"cannot add ignore rules to {exclude}: {exc}"
            raise ValueError(msg) from exc
        return rules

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
        """Return whether git tracks *target* under exactly its own spelling.

        A target outside the repository is not tracked by it.  An index entry
        that names it only under another case or normal form is neither
        answer: on a disk that keeps case apart it is a different file, on one
        that does not it is this one, and the guard cannot tell which, so it
        refuses rather than guess.

        Raises:
            TrackedSpellingError: Git tracks *target* only under
                another spelling; the message names that spelling.
            GitError: Git could not read the repository, so there is no answer.
        """
        located = self._located(target)
        if not located.is_relative_to(self._git.root):
            return False
        own = self._own(located.relative_to(self._git.root))
        spellings = self._index.matches(own)
        if spellings and own not in spellings:
            msg = f"{target} is tracked in git as {self._listed(spellings)}"
            raise TrackedSpellingError(msg)
        return bool(spellings)

    def verify_dir_untracked(self, target_dir: Path) -> None:
        """Raise ``ValueError`` if *target_dir* holds anything git or a user owns.

        Raises:
            ValueError: The directory is outside the repository, holds a
                tracked file, or holds another repository at any depth.  When
                git cannot list the directory the error is a
                :class:`~punt_vox.core.rooted_git.GitError`: an unreadable
                repository is never taken to hold no tracked files.
        """
        located = self._located(target_dir)
        if not located.is_relative_to(self._git.root):
            msg = f"refusing to purge directory outside repo: {target_dir}"
            raise ValueError(msg)
        rel = located.relative_to(self._git.root)
        if held := self._index.held(self._own(rel)):
            noun = "file" if len(held) == 1 else "files"
            msg = (
                f"refusing personal-scope purge of {target_dir}: "
                f"contains git-tracked {noun} {self._listed(held)}"
            )
            raise ValueError(msg)
        self._refuse_nested_repository(located, target_dir)

    @staticmethod
    def _listed(entries: tuple[str, ...]) -> str:
        """Name the first two index *entries*, as ``git ls-files`` prints them."""
        named = ", ".join(repr(entry) for entry in entries[:2])
        rest = len(entries) - 2
        return f"{named} and {rest} more" if rest > 0 else named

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

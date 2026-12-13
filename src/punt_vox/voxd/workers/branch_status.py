"""Ask git whether a worker's branch exists and what the default branch lacks."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.rooted_git import RootedGit
from punt_vox.voxd.workers.unsaved_work import UnsavedWork

if TYPE_CHECKING:
    from pathlib import Path


@final
class BranchStatus:
    """Probe a repository's branches; a broken probe is an error, never absence.

    Every question raises :class:`~punt_vox.rooted_git.GitError` (a
    ``ValueError``) when git cannot answer, and a checkout that holds files
    git cannot read is an error too: unknown is never read as clean.
    """

    __slots__ = ()

    @classmethod
    def has_branch(cls, project: Path, branch: str) -> bool:
        """Say whether the local branch exists.

        Reading a broken probe as absent would leave the branch behind while
        the record still said the discard succeeded.
        """
        return RootedGit(project).says(
            "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"
        )

    @classmethod
    def unsaved(cls, project: Path, worktree: Path, branch: str) -> UnsavedWork:
        """Report what retiring a worker would discard that no default branch has."""
        dirty, ignored = cls.checkout_state(worktree)
        commits, base = cls.commits_ahead(project, worktree, branch)
        return UnsavedWork(commits, dirty, base, ignored)

    @classmethod
    def edited(cls, worktree: Path) -> bool:
        """Say whether a launch that never ran left edits in its checkout.

        A launch killed at its deadline leaves a directory git never
        populated, with or without a ``.git`` link; nobody's work is in it,
        so a missing or unreadable index reads clean. Only a failed launch
        asks this; a worker that ran is asked :meth:`unsaved`.
        """
        pointer = worktree / ".git"
        gitdir = cls._gitdir(pointer)
        if gitdir is None or not (gitdir / "index").exists():
            return False
        return bool(
            RootedGit(worktree)
            .output("status", "--porcelain", "--untracked-files=normal")
            .strip()
        )

    @classmethod
    def checkout_state(cls, worktree: Path) -> tuple[bool, tuple[str, ...]]:
        """Say whether the checkout holds edits, and which ignored files.

        An absent or empty directory, or one holding only a ``.git`` link
        git never finished populating, is the launch's debris and reads
        clean. Any other directory git cannot read (its administrative
        entry pruned, its link gone) is unknown, never clean.

        Raises:
            ValueError: If the checkout holds files git cannot report on.
        """
        gitdir = cls._readable_gitdir(worktree)
        if gitdir is None or not (gitdir / "index").exists():
            return False, ()
        # Both flags name their mode, so status.showUntrackedFiles=no in the
        # repository's config cannot hide a file the retire would delete.
        lines = (
            RootedGit(worktree)
            .output("status", "--porcelain", "--untracked-files=normal", "--ignored")
            .splitlines()
        )
        ignored = tuple(line[3:] for line in lines if line.startswith("!! "))
        return len(lines) > len(ignored), ignored

    @classmethod
    def _readable_gitdir(
        cls, worktree: Path
    ) -> Path | None:  # PY-TS-14: None is a checkout holding nothing of anyone's.
        """Find the checkout's git state, or None when it is debris."""
        if not worktree.exists():
            return None
        gitdir = cls._gitdir(worktree / ".git")
        if gitdir is not None and gitdir.is_dir():
            return gitdir
        if cls._holds_files(worktree):
            raise ValueError(
                f"the worktree {worktree} holds files git cannot read; "
                "retire it with --force to discard them"
            )
        return None

    @staticmethod
    def _holds_files(worktree: Path) -> bool:
        """Check for anything in the directory besides its ``.git`` link."""
        return any(entry.name != ".git" for entry in worktree.iterdir())

    @staticmethod
    def _gitdir(
        pointer: Path,
    ) -> Path | None:  # PY-TS-14: None is a checkout with no git link at all.
        """Resolve where git keeps the checkout's own state."""
        if pointer.is_dir():
            return pointer
        if not pointer.is_file():
            return None
        gitdir = pointer.read_text().removeprefix("gitdir:").strip()
        # worktree.useRelativePaths writes the link relative to the checkout.
        return pointer.parent / gitdir

    @classmethod
    def commits_ahead(
        cls, project: Path, worktree: Path, branch: str
    ) -> tuple[int, str]:
        """Count the commits the default branch lacks, and name that branch.

        Counts the worker's branch and whatever the worktree's own ``HEAD``
        holds: commits made on a detached ``HEAD`` or another branch are
        reachable from no worker branch, and retiring the worktree orphans
        them. A commit counts as merged when the local default branch or its
        remote-tracking counterpart holds it. Squash-merged work shows as
        unmerged: the commits themselves never reached the default branch.

        Raises:
            ValueError: If the repository has no default branch to compare.
        """
        refs = cls._default_refs(project)
        tips = [f"refs/heads/{branch}"] if cls.has_branch(project, branch) else []
        root = project
        if (worktree / ".git").exists() and cls._gitdir(worktree / ".git"):
            root = worktree
            tips.append("HEAD")
        if not tips:
            return 0, refs[0]
        counted = RootedGit(root).output("rev-list", "--count", *tips, "--not", *refs)
        return int(counted), refs[0]

    @staticmethod
    def _default_refs(project: Path) -> tuple[str, ...]:
        """Name the one default branch: origin's HEAD target, else the checked out.

        Both the remote-tracking ref and its local twin count as holding a
        commit. Never a guess among candidate names: a commit that reached
        some other branch is not merged.
        """
        git = RootedGit(project)
        refs = tuple(
            name
            for name in BranchStatus._default_names(git)
            if name
            and git.says("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        )
        if not refs:
            raise ValueError("the repository has no default branch to compare with")
        return refs

    @staticmethod
    def _default_names(git: RootedGit) -> tuple[str, ...]:
        """List the names the default branch goes by, before any is verified."""
        head = git.reply(
            "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"
        ).strip()
        if head:
            return head, head.removeprefix("origin/")
        return (git.reply("symbolic-ref", "--quiet", "--short", "HEAD").strip(),)

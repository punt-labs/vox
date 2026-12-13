"""Ask git whether a worker's branch exists and what the default branch lacks."""

from __future__ import annotations

from pathlib import Path
from typing import Final, final

from punt_vox.rooted_git import RootedGit
from punt_vox.voxd.workers.unsaved_work import UnsavedWork

# The newest HEAD reflog entries read for commits nothing else holds; the
# argument list stays far below the OS limit.
_REFLOG_DEPTH: Final = 200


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
        dirty, ignored = cls.checkout_state(project, worktree)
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
    def checkout_state(
        cls, project: Path, worktree: Path
    ) -> tuple[bool, tuple[str, ...]]:
        """Say whether the checkout holds edits, and which ignored files.

        An absent or empty directory, or one holding only a ``.git`` link
        git never finished populating, is the launch's debris and reads
        clean. Any other directory git cannot read (its administrative
        entry pruned, its link gone, its index missing, or a link to some
        other repository) is unknown, never clean. Edits git is told to look
        past (``assume-unchanged``, ``skip-worktree``, a submodule's commits
        under ``diff.ignoreSubmodules``) count as edits.

        Raises:
            ValueError: If the checkout holds files git cannot report on.
        """
        gitdir = cls._readable_gitdir(worktree)
        if gitdir is None:
            return False, ()
        cls._verify_owner(project, worktree)
        if not (gitdir / "index").exists():
            return cls._without_index(worktree)
        git = RootedGit(worktree)
        lines = cls._status(git)
        ignored = tuple(line[3:] for line in lines if line.startswith("!! "))
        return len(lines) > len(ignored) or cls._hides_edits(git), ignored

    @staticmethod
    def _without_index(worktree: Path) -> tuple[bool, tuple[str, ...]]:
        """Read a checkout git never indexed: debris if empty, else unknown."""
        if BranchStatus._holds_files(worktree):
            raise ValueError(
                f"the worktree {worktree} holds files and no git index; "
                "retire it with --force to discard them"
            )
        return False, ()

    @staticmethod
    def _status(git: RootedGit) -> list[str]:
        """List what git reports.

        Every flag names its mode, so a repository's own config cannot hide
        a file or a submodule the retire would delete.
        """
        return git.output(
            "status",
            "--porcelain",
            "--untracked-files=normal",
            "--ignore-submodules=none",
            "--ignored",
        ).splitlines()

    @staticmethod
    def _hides_edits(git: RootedGit) -> bool:
        """Check for files told to look unchanged.

        ``assume-unchanged`` and ``skip-worktree`` keep their edits out of
        status.
        """
        return any(
            line[:1].islower() or line[:1] == "S"
            for line in git.output("ls-files", "-v").splitlines()
        )

    @staticmethod
    def _verify_owner(project: Path, worktree: Path) -> None:
        """Raise unless git says this directory is a worktree of *project*.

        A ``.git`` link or ``core.worktree`` that points elsewhere makes git
        answer for another checkout; its clean result says nothing about
        the files in this directory.
        """
        top, common = (
            RootedGit(worktree)
            .output("rev-parse", "--show-toplevel", "--git-common-dir")
            .splitlines()
        )
        wanted = RootedGit(project).output("rev-parse", "--git-common-dir").strip()
        if (
            Path(top).resolve() != worktree.resolve()
            or (worktree / common).resolve() != (project / wanted).resolve()
        ):
            raise ValueError(
                f"the checkout at {worktree} is not a worktree of {project}; "
                "retire it with --force to discard it"
            )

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
        root, tips = cls._tips(project, worktree, branch)
        base = refs[0].removeprefix("refs/heads/").removeprefix("refs/remotes/")
        if not tips:
            return 0, base
        counted = RootedGit(root).output("rev-list", "--count", *tips, "--not", *refs)
        return int(counted), base

    @classmethod
    def _tips(
        cls, project: Path, worktree: Path, branch: str
    ) -> tuple[Path, list[str]]:
        """Pick where to ask and which commits could hold the worker's work."""
        tips = [f"refs/heads/{branch}"] if cls.has_branch(project, branch) else []
        if not (worktree / ".git").exists() or not cls._gitdir(worktree / ".git"):
            return project, tips
        # A commit made on a detached HEAD and left behind by checking a
        # branch out again is reachable from the HEAD reflog alone, which
        # goes with the worktree's administrative entry.
        return worktree, [*tips, "HEAD", *cls._reflog(worktree)]

    @staticmethod
    def _reflog(worktree: Path) -> list[str]:
        """List the commits this worktree's ``HEAD`` has pointed at, newest first."""
        shown = RootedGit(worktree).output(
            "reflog", "show", "--format=%H", f"-n{_REFLOG_DEPTH}", "HEAD"
        )
        return list(dict.fromkeys(shown.split()))

    @staticmethod
    def _default_refs(project: Path) -> tuple[str, ...]:
        """Name the one default branch: origin's HEAD target, else the checked out.

        Both the remote-tracking ref and its local twin count as holding a
        commit. Only fully qualified refs, so a tag or branch of the same
        short name never stands in for the default branch, and never a guess
        among candidate names: a commit that reached some other branch is not
        merged.
        """
        git = RootedGit(project)
        refs = tuple(
            name
            for name in BranchStatus._default_names(git)
            if name.startswith("refs/")
            and git.says("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        )
        if not refs:
            raise ValueError("the repository has no default branch to compare with")
        return refs

    @staticmethod
    def _default_names(git: RootedGit) -> tuple[str, ...]:
        """List the qualified names the default branch goes by, unverified."""
        head = git.reply("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD").strip()
        if head:
            return head, head.replace("refs/remotes/origin/", "refs/heads/", 1)
        return (git.reply("symbolic-ref", "--quiet", "HEAD").strip(),)

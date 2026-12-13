"""Ask git whether a worker's branch exists and what the default branch lacks."""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple, final

from punt_vox.rooted_git import RootedGit
from punt_vox.types_worker_deadlines import WorkerDeadlines
from punt_vox.voxd.workers.unsaved_work import UnsavedWork


class Tips(NamedTuple):
    """The branch's tip and every commit its worktree's history could hold."""

    branch: str
    commits: tuple[str, ...]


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
    def unsaved(
        cls, project: Path, worktree: Path, branch: str, *, launched: bool = True
    ) -> UnsavedWork:
        """Report what retiring a worker would discard that no default branch has.

        A launch that failed ran no worker, so a checkout git never finished
        populating is its debris. Commits, edits and ignored files still
        count whatever ended the launch.
        """
        dirty, ignored = (
            cls.checkout_state(project, worktree)
            if launched
            else cls._launch_state(project, worktree, branch)
        )
        commits, base = cls.commits_ahead(project, worktree, branch, launched=launched)
        return UnsavedWork(commits, dirty, base, ignored)

    @classmethod
    def _holds_unknown(
        cls, project: Path, worktree: Path, branch: str, *, launched: bool
    ) -> bool:
        """Check for files in a checkout git holds no entry for.

        A worker that ran may have edited any file; only a failed launch's
        directory may hold what its own checkout wrote.
        """
        if not worktree.is_dir():
            return False
        if launched:
            return cls._holds_files(worktree)
        return bool(cls._foreign_files(project, worktree, branch))

    @staticmethod
    def _foreign_files(project: Path, worktree: Path, branch: str) -> list[str]:
        """List the files of an unindexed checkout that its branch never tracked."""
        if not worktree.is_dir():
            return []
        start = "HEAD"
        if BranchStatus.has_branch(project, branch):
            start = f"refs/heads/{branch}"
        listing = RootedGit(project).output("ls-tree", "-r", "--name-only", "-z", start)
        tracked = set(listing.split("\0"))
        found = (
            path.relative_to(worktree).as_posix()
            for path in worktree.rglob("*")
            if not path.is_dir() and path.relative_to(worktree).parts[0] != ".git"
        )
        return sorted(name for name in found if name not in tracked)

    @classmethod
    def _launch_state(
        cls, project: Path, worktree: Path, branch: str
    ) -> tuple[bool, tuple[str, ...]]:
        """Read a failed launch's checkout.

        A directory git never indexed is debris only when every file in it is
        one the launch's own checkout would have written: tracked at the
        branch's start. Any other file is someone's, and git cannot say what
        it is.
        """
        gitdir = cls._gitdir(worktree / ".git")
        if gitdir is None or not (gitdir / "index").exists():
            foreign = cls._foreign_files(project, worktree, branch)
            if foreign:
                raise ValueError(
                    f"the worktree {worktree} holds files git cannot read "
                    f"({', '.join(foreign[:5])}); retire it with --force to "
                    "discard them"
                )
            return False, ()
        lines = cls._status(RootedGit(worktree))
        ignored = tuple(line[3:] for line in lines if line.startswith("!! "))
        return len(lines) > len(ignored), ignored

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
        if (gitdir / "modules").is_dir() and any((gitdir / "modules").iterdir()):
            raise ValueError(
                f"the worktree {worktree} has initialized submodules, whose "
                "commits and edits git cannot report here and plain removal "
                "refuses; retire it with --force to discard them"
            )
        if not (gitdir / "index").exists():
            return cls._without_index(worktree)
        git = RootedGit(worktree)
        lines = cls._status(git)
        ignored = tuple(line[3:] for line in lines if line.startswith("!! "))
        return len(lines) > len(ignored) or cls._hides_edits(git, worktree), ignored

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

    @classmethod
    def _hides_edits(cls, git: RootedGit, worktree: Path) -> bool:
        """Check for files told to look unchanged whose content is not the index's.

        ``assume-unchanged`` and ``skip-worktree`` keep their edits out of
        status. A skip-worktree file absent from disk (outside a sparse
        checkout's cone) hides nothing.
        """
        for entry in git.output("ls-files", "-v", "-z").split("\0"):
            if entry[:1].islower() or (
                entry[:1] == "S" and cls._differs(git, worktree, entry[2:])
            ):
                return True
        return False

    @staticmethod
    def _differs(git: RootedGit, worktree: Path, path: str) -> bool:
        """Check whether the file on disk holds anything but the staged content."""
        found = worktree / path
        if not found.exists() and not found.is_symlink():
            return False
        staged = git.output("ls-files", "-s", "-z", "--", path).split()[1]
        return git.output("hash-object", "--", path).strip() != staged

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
        cls, project: Path, worktree: Path, branch: str, *, launched: bool = True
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
        tips = cls.history(project, worktree, branch, launched=launched).commits
        base = refs[0].removeprefix("refs/heads/").removeprefix("refs/remotes/")
        return cls._unmerged(project, tips, refs), base

    @classmethod
    def history(
        cls, project: Path, worktree: Path, branch: str, *, launched: bool = True
    ) -> Tips:
        """List every commit that could hold the worker's work.

        The branch's tip and what the worktree's own ``HEAD`` and its whole
        reflog name: a commit made on a detached ``HEAD`` and left behind by
        checking a branch out again is reachable from the reflog alone. Git
        keeps both in the project's administrative entry, so they are read
        from there, whether or not the checkout directory is still in place.

        Raises:
            ValueError: If git cannot read the entry that exists.
        """
        git = RootedGit(project)
        tip = git.reply("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
        admin = cls.admin_entry(project, worktree)
        if admin is None:
            if cls._holds_unknown(project, worktree, branch, launched=launched):
                raise ValueError(
                    f"git holds no entry for the checkout at {worktree}, which "
                    "holds files; retire it with --force to discard them"
                )
            return Tips(tip.strip(), tuple(filter(None, [tip.strip()])))
        where = f"--git-dir={admin}"
        head = git.reply(where, "rev-parse", "--verify", "--quiet", "HEAD")
        logged = git.output(where, "reflog", "show", "--format=%H", "HEAD")
        found = dict.fromkeys(
            filter(None, [tip.strip(), head.strip(), *logged.split()])
        )
        return Tips(tip.strip(), tuple(found))

    @classmethod
    def admin_entry(
        cls, project: Path, worktree: Path
    ) -> Path | None:  # PY-TS-14: None when git holds no entry for this checkout.
        """Find the project's own administrative entry for this worktree.

        Only the entry whose ``gitdir`` names this checkout counts, never
        another worktree's.
        """
        common = Path(
            RootedGit(project).output("rev-parse", "--git-common-dir").strip()
        )
        entries = (project / common / "worktrees").resolve()
        if not entries.is_dir():
            return None
        wanted = worktree.resolve() / ".git"
        for entry in entries.iterdir():
            link = entry / "gitdir"
            # worktree.useRelativePaths writes the link relative to the entry.
            if (
                link.is_file()
                and (entry / link.read_text().strip()).resolve() == wanted
            ):
                return entry
        return None

    @staticmethod
    def _unmerged(project: Path, tips: tuple[str, ...], refs: tuple[str, ...]) -> int:
        """Count the distinct commits of *tips* the default branch lacks."""
        size = WorkerDeadlines.HISTORY_BATCH
        if len(tips) > size * WorkerDeadlines.HISTORY_BATCHES:
            raise ValueError(
                f"its history names {len(tips)} commits, too many to check in "
                "time; retire it with --force to discard it"
            )
        git = RootedGit(project)
        lacking: set[str] = set()
        for start in range(0, len(tips), size):
            batch = tips[start : start + size]
            lacking.update(git.output("rev-list", *batch, "--not", *refs).split())
        return len(lacking)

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
            raise ValueError(
                "the repository has no default branch to compare with (its HEAD is "
                "detached and origin has no HEAD); check out a branch, or retire "
                "with --force"
            )
        return refs

    @staticmethod
    def _default_names(git: RootedGit) -> tuple[str, ...]:
        """List the qualified names the default branch goes by, unverified."""
        head = git.reply("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD").strip()
        if head:
            return head, head.replace("refs/remotes/origin/", "refs/heads/", 1)
        return (git.reply("symbolic-ref", "--quiet", "HEAD").strip(),)

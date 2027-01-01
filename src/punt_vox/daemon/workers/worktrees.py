"""Create a worker's git worktree, and discard one whose launch never started."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import signal
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, final
from uuid import UUID

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.branch_status import BranchStatus, Tips
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.git_failure import (
    DiscardError,
    GitFailure,
    WorktreeInUseError,
)
from punt_vox.daemon.workers.own_checkout import (
    require_own_checkout,
    surviving_repository,
)
from punt_vox.daemon.workers.unsaved_work import UnsavedWork
from punt_vox.daemon.workers.worker_checkout import WorkerCheckout

if TYPE_CHECKING:
    from punt_vox.daemon.workers.model import WorkerRecord

logger = logging.getLogger(__name__)

_WORKTREE_LEAF: Final = "worktree"


@final
class WorkerWorktrees:
    """Own the git commands that make and unmake a worker's checkout."""

    CREATE_DEADLINE: ClassVar[int] = WorkerDeadlines.CREATE
    __slots__ = ()

    def create(self, project: Path, worktree: Path, branch: str) -> None:
        """Keep the source checkout untouched and retain the new branch.

        The elapsed time is logged on every exit, so a slow repository shows
        up whether git finished, failed, or ran past the deadline.
        """
        started = time.monotonic()
        try:
            self._add(project, worktree, branch)
        except OSError:
            # git missing from PATH, or no file descriptor to spawn it with.
            self._timed(project, started, "could not start after")
            raise
        except subprocess.TimeoutExpired as exc:
            self._timed(project, started, "timed out after")
            raise ValueError(
                "worker start timed out creating the worktree after "
                f"{self.CREATE_DEADLINE} s"
            ) from exc
        except subprocess.CalledProcessError as exc:
            self._timed(project, started, "failed in")
            failure = GitFailure(exc)
            logger.warning("Worker worktree could not be created: %s", failure)
            raise ValueError(
                f"worker start could not create the worktree: {failure.reason}"
            ) from exc
        self._timed(project, started, "created in")

    @classmethod
    def _add(cls, project: Path, worktree: Path, branch: str) -> None:
        """Run ``git worktree add`` in its own session, under the deadline.

        git may spawn hooks; past the deadline the whole process group is
        killed, so nothing keeps writing into a directory the discard is
        about to remove.
        """
        argv = [
            "git",
            "-C",
            str(project),
            "worktree",
            "add",
            # Progress lines ("Preparing worktree ...") would otherwise reach
            # stderr ahead of the fatal line the agent needs to hear.
            "--quiet",
            "-b",
            branch,
            str(worktree),
        ]
        with subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as process:
            try:
                _, stderr = process.communicate(timeout=cls.CREATE_DEADLINE)
            except subprocess.TimeoutExpired:
                cls._kill_group(process)
                raise
            if process.returncode:
                raise subprocess.CalledProcessError(
                    process.returncode, argv, stderr=stderr
                )

    @staticmethod
    def _kill_group(process: subprocess.Popen[str]) -> None:
        """Kill git and everything it spawned; the group is its own session."""
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()

    @staticmethod
    def _timed(project: Path, started: float, outcome: str) -> None:
        logger.info(
            "Worker worktree for %s %s %.1f s",
            project.name,
            outcome,
            time.monotonic() - started,
        )

    def discard_recorded(
        self, record: WorkerRecord, *, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> WorkerRecord:
        """Discard a worker's worktree and note the outcome on its record.

        A discard that fails is logged with the git command and its stderr,
        paths scrubbed, and recorded as ``discard_error``; the steps that did
        run stay on the record as ``discard_steps`` so a partial discard is
        reported as one. The error is not raised: the caller reads the record.

        Only the automatic discard of a failed launch is lenient: that launch
        ran no worker, so its half-made directory is debris. A retire, forced
        or not, always runs the full check.
        """
        note: dict[str, object] = {"worktree_discarded": True}
        try:
            note["discard_steps"] = self.discard(
                Path(record.project),
                Path(record.worktree),
                record.id,
                force=mode is DiscardMode.FORCE,
                launched=DiscardMode.ran(mode, record.last_report),
            )
        except WorktreeInUseError as exc:
            logger.warning("Worker %s worktree kept: %s", record.id, exc)
            note = {mode.marker("skipped"): str(exc)}
        except (ValueError, DiscardError) as exc:
            # ValueError: a guard refused before any step ran.
            detail = exc if isinstance(exc, DiscardError) else GitFailure(exc)
            logger.warning("Worker %s worktree discard failed: %s", record.id, detail)
            note = {mode.marker("error"): str(detail)}
            if isinstance(exc, DiscardError):
                note["discard_steps"] = [str(step) for step in exc.args]
        return replace(record, last_report={**record.last_report, **note})

    def discard(
        self,
        project: Path,
        worktree: Path,
        worker_id: str,
        *,
        force: bool = False,
        launched: bool = True,
    ) -> list[str]:
        """Remove only this worker's own worktree and its vox-worker branch.

        The path must be the inventory's ``<worker-id>/worktree`` and the
        branch is derived from the id, so no other checkout or branch can be
        removed. Unless *force*, unmerged commits (on the branch or the
        worktree's ``HEAD``), uncommitted changes and git-ignored files keep
        everything in place, and the branch is checked once more right before
        it is deleted. ``git worktree remove --force`` unregisters this
        worker's entry whether or not its directory still exists; the
        repository is never pruned, since that would drop another checkout
        whose directory is away for a moment. Every step runs even when an
        earlier one failed, and the failures are raised together as
        :class:`DiscardError`. An unforced discard whose directory is still
        there after a failed removal stops: git's entry and the branch stay.

        A launch that failed (*launched* false) ran no worker, so only edits
        made since keep the checkout; its half-made directory is debris.

        Returns:
            The steps that ran, each saying what was removed or already gone.
        """
        branch = self._own_branch(worktree, worker_id)
        if force:
            require_own_checkout(project, worktree, launched=launched)
            project = surviving_repository(project, worktree)
            if not project.exists():
                return self._discard_without_repository(project, worktree)
            seen = None
        else:
            # What git says of the directory is the better reason to give;
            # the ownership check still runs before anything is removed.
            seen = self._refuse_unsaved(project, worktree, branch, launched=launched)
            require_own_checkout(project, worktree, launched=launched)
        # Without force, git itself refuses to remove a tree that changed
        # since the check, and nothing is deleted behind its back.
        return self._discard_steps(
            project, worktree, branch, force=force or not launched, seen=seen
        )

    @staticmethod
    def _own_branch(worktree: Path, worker_id: str) -> str:
        """Name the worker's branch, once the path is proven to be its own."""
        owner = str(UUID(worker_id))
        if worktree.name != _WORKTREE_LEAF or worktree.parent.name != owner:
            raise ValueError(f"not the worker's own worktree: {worktree}")
        return f"vox-worker/{owner}"

    def _discard_steps(
        self,
        project: Path,
        worktree: Path,
        branch: str,
        *,
        force: bool,
        seen: Tips | None,  # PY-TS-14: None when nothing was checked, a forced run.
    ) -> list[str]:
        """Run the steps, then report what ran or raise what failed.

        Without force the steps stop at the first failure that leaves the
        directory in place: git's entry and the branch that name it stay, so
        nothing is orphaned.
        """
        self._refuse_changed(project, worktree, branch, seen, force=force)
        existed = worktree.exists()
        done: list[str] = []
        failures = self._remove_checkout(project, worktree, force=force)
        if not worktree.exists():
            done.append(self._tree_said(worktree, existed=existed))
        elif failures:
            # The directory is still there: git's entry and the branch that
            # name it stay, in force mode too.
            failures.args = tuple(done)
            raise failures
        failures.attempt(
            "admin", lambda: done.extend(self._remove_admin_entry(project, worktree))
        )
        tip = seen.branch if seen is not None else ""
        failures.attempt(
            "branch",
            lambda: done.append(
                self._delete_branch(project, worktree, branch, tip=tip, force=force)
            ),
        )
        failures.attempt("rmdir", lambda: self._remove_empty_parent(worktree))
        if failures:
            failures.args = tuple(done)
            raise failures
        return done

    def _remove_checkout(
        self, project: Path, worktree: Path, *, force: bool
    ) -> DiscardError:
        """Unregister the worktree and delete its directory, collecting failures.

        Unforced, a failed unregistering stops here: the directory is never
        deleted behind git's refusal.
        """
        failures = DiscardError()
        failures.attempt(
            "remove", lambda: self._unregister(project, worktree, force=force)
        )
        if not (failures and not force):
            failures.attempt("rmtree", lambda: self._remove_tree(worktree, force=force))
        return failures

    def _refuse_changed(
        self,
        project: Path,
        worktree: Path,
        branch: str,
        seen: Tips | None,  # PY-TS-14: None only when nothing was checked.
        *,
        force: bool,
    ) -> None:
        """Refuse before anything is removed, if removing would now lose work.

        A locked checkout, a branch some other worktree has checked out, a
        history that moved since the check, and files that appeared since
        (git's own removal ignores the ignored ones) all keep everything.
        """
        admin = None if force else BranchStatus.admin_entry(project, worktree)
        if admin is not None and (admin / "locked").exists():
            raise WorktreeInUseError(
                f"the worktree {worktree} is locked; unlock it, or retire it "
                "with --force"
            )
        self._refuse_checked_out(project, worktree, branch)
        if seen is not None:
            WorkerWorktrees._refuse_moved(
                project, worktree, branch, seen, launched=not force
            )

    @staticmethod
    def _refuse_moved(
        project: Path, worktree: Path, branch: str, seen: Tips, *, launched: bool
    ) -> None:
        """Refuse when the history or the checkout's files changed since the check."""
        if (
            BranchStatus.history(
                WorkerCheckout(project, worktree, branch), launched=launched
            )
            != seen
        ):
            raise WorktreeInUseError(
                f"the history of {branch} changed since the check; kept"
            )
        dirty, ignored = BranchStatus.edits(
            WorkerCheckout(project, worktree, branch), launched=launched
        )
        if dirty or ignored:
            found = UnsavedWork(0, dirty, "", ignored).found()
            raise WorktreeInUseError(f"it gained {found} since the check; kept")

    @staticmethod
    def _tree_said(worktree: Path, *, existed: bool) -> str:
        """Say whether the discard removed the worktree or found it gone."""
        return (
            f"worktree removed: {worktree}"
            if existed
            else f"worktree already absent: {worktree}"
        )

    @staticmethod
    def _refuse_unsaved(
        project: Path, worktree: Path, branch: str, *, launched: bool
    ) -> Tips:
        """Raise when work nobody saved sits in the checkout or on the branch.

        Work someone left is theirs now; a stop stays non-destructive and the
        discard waits for ``--force``. Returns the history the check saw, so
        the removal can tell whether it changed since.
        """
        seen = BranchStatus.history(
            WorkerCheckout(project, worktree, branch), launched=launched
        )
        unsaved = BranchStatus.unsaved(
            WorkerCheckout(project, worktree, branch), launched=launched
        )
        if unsaved.present:
            raise WorktreeInUseError(
                f"it holds {unsaved.found()}; retire it with --force to discard them"
            )
        return seen

    def _discard_without_repository(
        self, repository: Path, worktree: Path
    ) -> list[str]:
        """Clear a forced retire whose *repository* does not exist.

        Nothing can unregister the worktree or delete the branch, so only the
        directory goes; the reply says what could not be done.
        """
        logger.warning(
            "No worker repository at %s: removing %s without git",
            repository,
            worktree,
        )
        existed = worktree.exists()
        self._remove_tree(worktree, force=True)
        self._remove_empty_parent(worktree)
        return [
            self._tree_said(worktree, existed=existed),
            f"branch not deleted: no repository at {repository}",
        ]

    def _unregister(self, project: Path, worktree: Path, *, force: bool) -> None:
        if not self._registered(project, worktree):
            return
        if worktree.is_dir() and not (worktree / ".git").exists():
            # git refuses to remove a directory whose .git file is gone
            # ("validation failed"); the admin step drops its entry instead.
            # A directory that is wholly missing git unregisters itself.
            return
        # Two --force: git locks a worktree ("initializing") while adding
        # it, and a run killed at the deadline leaves that lock in place.
        # Only a discard that may lose work asks for them; a plain remove
        # refuses a tree with modified or untracked files.
        flags = ("--force", "--force") if force else ()
        self._git(project, "worktree", "remove", *flags, str(worktree))

    @staticmethod
    def _remove_tree(worktree: Path, *, force: bool) -> None:
        """Delete what is left of the directory, but never files nobody saved."""
        if not worktree.exists():
            return
        if not force and any(entry.name != ".git" for entry in worktree.iterdir()):
            raise WorktreeInUseError(
                f"the worktree {worktree} still holds files; kept, retire it "
                "with --force to discard them"
            )
        shutil.rmtree(worktree)

    def _remove_admin_entry(self, project: Path, worktree: Path) -> list[str]:
        """Drop this worker's own ``.git/worktrees`` entry when git would not.

        An add killed at the deadline can leave the directory without its
        ``.git`` file; ``git worktree remove`` then fails validation and the
        admin entry keeps the branch checked out. Only the entry whose
        ``gitdir`` names this worktree is removed, never the repository's
        other entries.
        """
        if not self._registered(project, worktree):
            return []
        admin = BranchStatus.admin_entry(project, worktree)
        if admin is None:
            return []
        shutil.rmtree(admin)
        return [f"git entry removed: {admin.name}"]

    def _delete_branch(
        self, project: Path, worktree: Path, branch: str, *, tip: str, force: bool
    ) -> str:
        """Delete the branch unless a commit reached it since the first check.

        Unforced, the branch goes only if it is still at the commit the check
        saw: git deletes it compare-and-swap, so a commit that lands between
        the merged check and the delete is never lost.
        """
        if not BranchStatus.has_branch(project, branch):
            return f"branch already absent: {branch}"
        if force and not tip:
            self._git(project, "branch", "-D", branch)
            return f"branch deleted: {branch}"
        self._refuse_checked_out(project, worktree, branch)
        ahead, base = BranchStatus.commits_ahead(
            WorkerCheckout(project, worktree, branch)
        )
        if ahead:
            raise WorktreeInUseError(
                f"branch {branch} has {ahead} commit(s) not in {base}; kept"
            )
        if not tip:
            raise WorktreeInUseError(f"branch {branch} appeared after the check; kept")
        self._git(project, "update-ref", "-d", f"refs/heads/{branch}", tip)
        return f"branch deleted: {branch}"

    @staticmethod
    def _remove_empty_parent(worktree: Path) -> None:
        if worktree.parent.is_dir() and not any(worktree.parent.iterdir()):
            worktree.parent.rmdir()

    def _refuse_checked_out(self, project: Path, worktree: Path, branch: str) -> None:
        """Raise when a worktree other than this one is on *branch*.

        The project's own checkout counts; the worker's own worktree does not,
        since its removal is what the discard is about.
        """
        own = {str(worktree), str(worktree.resolve())}
        listing = self._git(project, "worktree", "list", "--porcelain")
        for block in listing.split("\n\n"):
            lines = block.splitlines()
            where = lines[0].removeprefix("worktree ") if lines else ""
            if f"branch refs/heads/{branch}" in lines and where not in own:
                raise WorktreeInUseError(
                    f"branch {branch} is checked out in {where}; kept"
                )

    def _registered(self, project: Path, worktree: Path) -> bool:
        listing = self._git(project, "worktree", "list", "--porcelain")
        return f"worktree {worktree.resolve()}\n" in listing or (
            f"worktree {worktree}\n" in listing
        )

    @staticmethod
    def _git(project: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(project), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout

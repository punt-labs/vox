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
    ``ValueError``) when git cannot answer.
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
        commits, base = cls.commits_ahead(project, branch)
        return UnsavedWork(commits, cls.has_changes(worktree), base)

    @classmethod
    def has_changes(cls, worktree: Path) -> bool:
        """Say whether the checkout holds edits the launch did not make.

        A kill at the deadline can land after git wrote the ``.git`` pointer
        and before its first index write; status then lists every tracked
        file as deleted. A checkout with no index is the launch's debris,
        never anyone's work, so it is discarded like an empty directory.
        """
        pointer = worktree / ".git"
        if not pointer.exists() or not cls._index_written(pointer):
            return False
        return bool(RootedGit(worktree).output("status", "--porcelain").strip())

    @staticmethod
    def _index_written(pointer: Path) -> bool:
        """Say whether git finished populating the checkout behind *pointer*."""
        if pointer.is_dir():
            return (pointer / "index").exists()
        gitdir = pointer.read_text().removeprefix("gitdir:").strip()
        # worktree.useRelativePaths writes the link relative to the checkout.
        return (pointer.parent / gitdir / "index").exists()

    @classmethod
    def commits_ahead(cls, project: Path, branch: str) -> tuple[int, str]:
        """Count the branch's commits the default branch lacks, and name it.

        A commit counts as merged when the local default branch or its
        remote-tracking counterpart holds it. Squash-merged work shows as
        unmerged: the commits themselves never reached the default branch.

        Raises:
            ValueError: If the repository has no default branch to compare.
        """
        refs = cls._default_refs(project)
        if not cls.has_branch(project, branch):
            return 0, refs[0]
        git = RootedGit(project)
        counts = [
            int(git.output("rev-list", "--count", f"{ref}..refs/heads/{branch}"))
            for ref in refs
        ]
        return min(counts), refs[0]

    @staticmethod
    def _default_refs(project: Path) -> tuple[str, ...]:
        """Name the default branch: origin's HEAD and its local twin, else main."""
        git = RootedGit(project)
        head = git.reply(
            "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"
        ).strip()
        names = (head, head.removeprefix("origin/")) if head else ("main", "master")
        refs = tuple(
            name
            for name in names
            if git.says("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        )
        if not refs:
            raise ValueError("the repository has no default branch to compare with")
        return refs

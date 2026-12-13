"""What a worker's branch and checkout hold that no default branch has."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UnsavedWork:
    """Commits missing from the default branch, and uncommitted edits."""

    commits: int
    dirty: bool
    base: str

    @property
    def merged(self) -> bool:
        """Check that every commit of the branch is in the default branch."""
        return self.commits == 0

    @property
    def present(self) -> bool:
        """Check whether retiring the worker would discard anything unsaved."""
        return self.commits > 0 or self.dirty

    def refusal(self, worker_id: str) -> str:
        """Say which unsaved work stops a retire, and how to override it."""
        found: list[str] = []
        if self.commits:
            noun = "commit" if self.commits == 1 else "commits"
            found.append(f"{self.commits} {noun} not in {self.base}")
        if self.dirty:
            found.append("uncommitted changes in its worktree")
        return (
            f"Worker {worker_id} has {' and '.join(found)}; "
            "retire it with --force to discard them"
        )

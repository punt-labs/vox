"""What a worker's branch and checkout hold that no default branch has."""

from __future__ import annotations

from dataclasses import dataclass

_NAMED = 5


@dataclass(frozen=True, slots=True)
class UnsavedWork:
    """Commits missing from the default branch, edits, and git-ignored files.

    Ignored files (``.env``, build output, a scratch ``.tmp/``) are in no
    commit and git never lists them as changes, yet deleting the checkout
    deletes them, so they count as work a retire would lose.
    """

    commits: int
    dirty: bool
    base: str
    ignored: tuple[str, ...] = ()

    @property
    def merged(self) -> bool:
        """Check that every commit of the branch is in the default branch."""
        return self.commits == 0

    @property
    def present(self) -> bool:
        """Check whether retiring the worker would discard anything unsaved."""
        return self.commits > 0 or self.dirty or bool(self.ignored)

    def found(self) -> str:
        """Name each kind of unsaved work, ignored files by path."""
        found = [
            self._commits_clause() if self.commits else "",
            "uncommitted changes in its worktree" if self.dirty else "",
            self._ignored_clause() if self.ignored else "",
        ]
        return " and ".join(filter(None, found))

    def _commits_clause(self) -> str:
        noun = "commit" if self.commits == 1 else "commits"
        return f"{self.commits} {noun} not in {self.base}"

    def _ignored_clause(self) -> str:
        shown = ", ".join(self.ignored[:_NAMED])
        more = len(self.ignored) - _NAMED
        tail = f" and {more} more" if more > 0 else ""
        return f"git-ignored files in its worktree ({shown}{tail})"

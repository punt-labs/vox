"""Answer whether git tracks a path, under every spelling a disk may open it by."""

from __future__ import annotations

import unicodedata
from functools import cached_property
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.rooted_git import RootedGit

__all__ = ["TrackedPaths"]

# A repository-relative path that names the root itself.
_ROOT = "."


@final
class TrackedPaths:
    """The index of one repository, asked about repository-relative paths.

    Git matches index paths by their exact spelling, but a disk that ignores
    case opens ``notes.MD`` and ``.Punt-Labs/x`` as the tracked ``notes.md``
    and ``.punt-labs/x``.  Every component is therefore compared folded to
    one case and normal form, whatever ``core.ignorecase`` says: that setting
    is configuration copied with the repository, not a reading of the disk.
    On a disk that keeps case apart, a tracked case variant of a path is
    taken for the path, which errs toward refusing.  Git's own ``icase``
    pathspec folds ASCII only.  The folded index is read once, on the first
    question, and kept for the life of the object: one command's run.
    """

    _git: RootedGit

    def __new__(cls, git: RootedGit) -> Self:
        """Bind *git*; nothing is asked of it until the first question."""
        self = super().__new__(cls)
        self._git = git
        return self

    def tracks(self, path: str) -> bool:
        """Return whether the index holds the file at *path* under any spelling.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        return self._folded(path) in self._folded_index

    def holds(self, path: str) -> bool:
        """Return whether the index holds *path* or anything below it.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        if path == _ROOT:
            # Index paths carry no ``./`` prefix: the root holds them all.
            return bool(self._folded_index)
        key = self._folded(path)
        return any(
            entry == key or entry.startswith(f"{key}/") for entry in self._folded_index
        )

    @cached_property
    def _folded_index(self) -> frozenset[str]:
        """Every index path, folded as :meth:`_folded` folds a name."""
        listing = self._git.output("ls-files", "-z")
        return frozenset(self._folded(path) for path in listing.split("\0") if path)

    @staticmethod
    def _folded(name: str) -> str:
        """Return *name* in one case and normal form, as a folding disk compares it."""
        return unicodedata.normalize(
            "NFC", unicodedata.normalize("NFC", name).casefold()
        )

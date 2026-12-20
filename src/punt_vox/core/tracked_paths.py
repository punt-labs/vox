"""Answer whether git tracks a path, under every spelling a disk may open it by."""

from __future__ import annotations

from collections import defaultdict
from itertools import chain
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.folded_name import FoldedName

if TYPE_CHECKING:
    from punt_vox.core.rooted_git import RootedGit

__all__ = ["TrackedPaths", "TrackedSpellingError"]


class TrackedSpellingError(ValueError):
    """Git tracks a path only under another case or normal form.

    On a disk that keeps case apart the tracked entry is a different file; on
    one that folds it is this file.  Nothing in the repository says which, so
    a caller that would write the path stops rather than guess.  The message
    names the spelling the index holds, which ``git ls-files`` prints.
    """


@final
class TrackedPaths:
    """A snapshot of one repository's index, asked about repository-relative paths.

    Git matches index paths by their exact spelling, but a disk that ignores
    case opens ``notes.MD`` and ``.Punt-Labs/x`` as the tracked ``notes.md``
    and ``.punt-labs/x``.  Every component is therefore compared folded to
    one case and normal form, whatever ``core.ignorecase`` says: that setting
    is configuration copied with the repository, not a reading of the disk.
    On a disk that keeps case apart, a tracked case variant of a path is
    taken for the path, which errs toward refusing.  Git's own ``icase``
    pathspec folds ASCII only.  The index is read once, when the snapshot is
    made, and every answer comes from that one reading.
    """

    __slots__ = ("_spellings",)
    # Each folded name the index holds, with its entries as git spells them,
    # in index order.
    _spellings: dict[FoldedName, tuple[str, ...]]

    def __new__(cls, git: RootedGit) -> Self:
        """Read the index of *git*'s repository.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        self = super().__new__(cls)
        groups: defaultdict[FoldedName, list[str]] = defaultdict(list)
        # The listing ends in a NUL, which leaves one empty name to drop.
        for entry in filter(None, git.output("ls-files", "-z").split("\0")):
            groups[FoldedName(entry)].append(entry)
        self._spellings = {name: tuple(entries) for name, entries in groups.items()}
        return self

    def matches(self, path: str) -> tuple[str, ...]:
        """Return the index entries that name the file at *path*, as git spells them.

        An empty tuple means untracked.  Each entry is a path ``git ls-files``
        prints, so a refusal can name what the repository actually tracks.
        """
        return self._spellings.get(FoldedName(path), ())

    def held(self, path: str) -> tuple[str, ...]:
        """Return the index entries at *path* or below it, as git spells them."""
        directory = FoldedName(path)
        below = (
            entries
            for name, entries in self._spellings.items()
            if directory.contains(name)
        )
        return tuple(chain.from_iterable(below))

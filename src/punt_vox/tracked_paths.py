"""Answer whether git tracks a path, under every spelling a disk may open it by."""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property
from typing import TYPE_CHECKING, Self, final

from punt_vox.folded_name import FoldedName

if TYPE_CHECKING:
    from punt_vox.rooted_git import RootedGit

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

    def matches(self, path: str) -> tuple[str, ...]:
        """Return the index entries that name the file at *path*, as git spells them.

        An empty tuple means untracked.  Each entry is a path ``git ls-files``
        prints, so a refusal can name what the repository actually tracks.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        return self._by_name.get(FoldedName(path), ())

    def held(self, path: str) -> tuple[str, ...]:
        """Return the index entries at *path* or below it, as git spells them.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        directory = FoldedName(path)
        return tuple(
            entry for entry in self._entries if directory.contains(FoldedName(entry))
        )

    @cached_property
    def _entries(self) -> tuple[str, ...]:
        """Every index path, as git spells it, in index order."""
        listing = self._git.output("ls-files", "-z")
        return tuple(path for path in listing.split("\0") if path)

    @cached_property
    def _by_name(self) -> dict[FoldedName, tuple[str, ...]]:
        """The index entries grouped by their folded name."""
        groups: defaultdict[FoldedName, list[str]] = defaultdict(list)
        for entry in self._entries:
            groups[FoldedName(entry)].append(entry)
        return {name: tuple(spellings) for name, spellings in groups.items()}

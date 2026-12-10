"""Answer whether git tracks a path, under every spelling the disk opens it by."""

from __future__ import annotations

import unicodedata
from functools import cached_property
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.rooted_git import RootedGit

__all__ = ["TrackedPaths"]

# ``ls-files`` reads its arguments as pathspecs, where ``[1]`` and ``*`` are
# patterns: ``app[1]`` would match a tracked ``app1``.  The option makes git
# match each path character for character.
_LS_FILES = ("--literal-pathspecs", "ls-files")

# Where the disk ignores case, git records it here; one file then answers to
# every spelling that differs only in case or normal form.
_IGNORECASE = ("config", "--type=bool", "--get", "core.ignorecase")

# A repository-relative path that names the root itself.
_ROOT = "."


@final
class TrackedPaths:
    """The index of one repository, asked about repository-relative paths.

    Git matches index paths by their exact spelling.  Where the disk ignores
    case, ``notes.MD`` and ``.Punt-Labs/x`` open the tracked ``notes.md`` and
    ``.punt-labs/x``, so every component is compared folded.  Git's own
    ``icase`` pathspec folds ASCII only; the disk folds every letter and the
    normal form too.  The setting and the folded index are read once, on the
    first question, and kept for the life of the object: one command's run.
    """

    _git: RootedGit

    def __new__(cls, git: RootedGit) -> Self:
        """Bind *git*; nothing is asked of it until the first question."""
        self = super().__new__(cls)
        self._git = git
        return self

    def tracks(self, path: str) -> bool:
        """Return whether the index holds the file at *path*.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        if self._ignores_case:
            return self._folded(path) in self._folded_index
        return self._git.says(*_LS_FILES, "--error-unmatch", "--", path)

    def holds(self, path: str) -> bool:
        """Return whether the index holds *path* or anything below it.

        Raises:
            GitError: Git could not read the repository, so there is no answer.
        """
        if not self._ignores_case:
            return bool(self._git.output(*_LS_FILES, "--", path).strip())
        if path == _ROOT:
            # Index paths carry no ``./`` prefix: the root holds them all.
            return bool(self._folded_index)
        key = self._folded(path)
        return any(
            entry == key or entry.startswith(f"{key}/") for entry in self._folded_index
        )

    @cached_property
    def _ignores_case(self) -> bool:
        """Whether git says this repository's disk ignores case."""
        return self._git.reply(*_IGNORECASE).strip() == "true"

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

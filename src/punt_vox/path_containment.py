"""Decide whether a path lies in a directory by the directory's identity."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["Containment"]


@final
class Containment:
    """One directory, and which paths lie inside it however they are spelled.

    A resolved path keeps the spelling a link was written with, so a disk that
    ignores case holds ``/Repo/AGENTS.md`` inside ``/repo``, and ``/proc/self/cwd``
    names the working directory without its path. The test is therefore by
    identity (device and inode), never by comparing names: on a disk that keeps
    case ``/REPO`` beside ``/repo`` is another directory. An ancestor is
    identified by ``stat``, which needs the right to search it and not to read
    it, so a directory the user cannot list still counts.
    """

    __slots__ = ("_directory",)

    _directory: Path

    def __new__(cls, directory: Path) -> Self:
        """Bind *directory*, the one paths are tested against."""
        self = super().__new__(cls)
        self._directory = directory
        return self

    def holds(self, target: Path) -> bool:
        """Return whether *target* is the directory's own or lies below it."""
        try:
            self._anchor(self._directory, target)
        except ValueError:
            return False
        return True

    def relative(self, target: Path) -> Path:
        """Return *target* below the directory, spelled as *target* spells it.

        Raises:
            ValueError: *target* is not inside the directory.
        """
        return target.relative_to(self._anchor(self._directory, target))

    @classmethod
    def _anchor(cls, directory: Path, target: Path) -> Path:
        """Return the spelling of *directory* that *target* starts with.

        Raises:
            ValueError: *target* is not inside *directory*.
        """
        resolved = directory.resolve()
        if target.is_relative_to(resolved):
            return resolved
        identity = cls._identity(resolved)
        for ancestor in (target, *target.parents):
            if identity is not None and cls._identity(ancestor) == identity:
                return ancestor
        msg = f"{target} is not inside {directory}"
        raise ValueError(msg)

    @staticmethod
    def _identity(path: Path) -> tuple[int, int] | None:
        """Return *path*'s device and inode; ``None`` when it cannot be stat-ed.

        ``None`` is the answer for an absent or unsearchable path: it is
        identical to nothing, which is what the caller needs to know.
        """
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

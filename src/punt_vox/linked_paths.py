"""Refuse a path under a repository when a link stands anywhere along it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["LinkFreePaths"]


@final
class LinkFreePaths:
    """The paths enable or disable write under one repository, none through a link.

    A checkout can plant ``.punt-labs -> ../outside`` or ``.claude -> outside``
    and have every file vox writes, and every lock it takes, land beyond the
    repository. Each path is walked from the repository root, one component at
    a time, and refused at the first that is a symlink. Components that do not
    exist yet are fine: nothing is created, so this runs before any write.
    """

    __slots__ = ("_paths", "_root")

    _root: Path
    _paths: tuple[Path, ...]

    def __new__(cls, root: Path, *paths: Path) -> Self:
        """Bind *paths*, each under *root*, to be checked."""
        self = super().__new__(cls)
        self._root = root
        self._paths = paths
        return self

    def refuse_links(self) -> None:
        """Raise ``ValueError`` naming the first link met on any bound path.

        Raises:
            ValueError: A component of a bound path below the repository root
                is a symlink, or a bound path is not below the root.
        """
        for path in self._paths:
            self._refuse(path)

    def _refuse(self, path: Path) -> None:
        """Raise ``ValueError`` if a component of *path* below the root is a link."""
        if not path.is_relative_to(self._root):
            msg = f"{path} is outside the repository {self._root}"
            raise ValueError(msg)
        walked = self._root
        for part in path.relative_to(self._root).parts:
            walked /= part
            if walked.is_symlink():
                msg = (
                    f"{walked} is a symlink, so {path} would be written through "
                    "it; refusing"
                )
                raise ValueError(msg)

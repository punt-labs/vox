"""The directory a lock lives in, reached from a trusted root without a link."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.pinned_directory import PinnedDirectory

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from punt_vox.core.sibling_lock import SiblingLock

__all__ = ["LockSite"]


@final
class LockSite:
    """The directory of a lock: a trusted *root* and the names below it.

    Taking a lock by path would make its directories wherever a link on the way
    leads, and a directory swapped for a link after a check would be entered.
    :meth:`holding` makes and opens each name through its parent's descriptor
    without following a link, and takes the lock inside the last one.
    """

    __slots__ = ("_lock", "_parts", "_root")

    _lock: SiblingLock
    _root: Path
    _parts: tuple[str, ...]

    def __new__(cls, root: Path, lock: SiblingLock) -> Self:
        """Bind *lock* and the trusted *root* above the directory it lives in."""
        self = super().__new__(cls)
        self._lock = lock
        self._root = root
        self._parts = lock.path.parent.relative_to(root).parts
        return self

    @property
    def lock_path(self) -> Path:
        """Return the lock file's path."""
        return self._lock.path

    def refuse_links(self) -> None:
        """Raise ``ValueError`` if a directory from the root down is a symlink.

        Says so before anything is created, naming the link.
        """
        ancestor = self._root
        for part in self._parts:
            ancestor = ancestor / part
            if ancestor.is_symlink():
                msg = (
                    f"refusing to take the lock under {self._root}: {ancestor} "
                    "is a symlink that would put it outside the repository"
                )
                raise ValueError(msg)

    @contextlib.contextmanager
    def holding(self) -> Generator[None]:
        """Hold the lock, opened inside this directory and never by path."""
        with (
            PinnedDirectory.walked(self._root.resolve(), self._parts) as directory,
            self._lock.held(dir_fd=directory.fd),
        ):
            yield

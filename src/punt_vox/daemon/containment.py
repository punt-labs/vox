"""Resolve a client-supplied bare name within a daemon-owned root.

A wire client never names a daemon path. It supplies at most a **bare name** --
a recording id, or the part name inside a resolved album directory -- and the
daemon owns every path decision. :class:`ContainmentRoot` turns such a name into
a contained :class:`~pathlib.Path`: it validates the name through the shared
:class:`~punt_vox.core.bare_name.BareName` gate (rejecting anything absolute,
separator-bearing, traversing, empty, NUL-bearing, or non-printable) *before*
touching the filesystem, then resolves the candidate under its root and verifies
``is_relative_to`` *after* ``.resolve()`` so no symlink or normalization can
escape. An album's part is the exception: its name is held to the album folder,
but a link the user put there is followed. This is the security primitive shared
by recording naming, play/fetch references, and music-part fetch, so the
containment invariant is enforced in exactly one place and unit-testable without a
socket.
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.bare_name import BareName
from punt_vox.daemon.path_status import PathStatus

if TYPE_CHECKING:
    from punt_vox.daemon.programs.part_location import PartLocation

__all__ = ["ContainmentRoot"]

_PART_LABEL: Final = "part name"


@final
class ContainmentRoot:
    """Own a daemon root and validate every bare name resolved beneath it.

    ``label`` names what the client supplies (``"recording name"``,
    ``"part name"``) so a rejection reads in the caller's own vocabulary while the
    structural rules stay identical across every store.
    """

    __slots__ = ("_label", "_root")

    _root: Path
    _label: str

    def __new__(cls, root: Path, label: str) -> Self:
        """Create a containment root."""
        self = super().__new__(cls)
        self._root = root
        self._label = label
        return self

    @classmethod
    def for_album(cls, album_dir: Path) -> Self:
        """Return the root that admits only part names inside *album_dir*."""
        return cls(album_dir, _PART_LABEL)

    @classmethod
    def part_file(cls, location: PartLocation) -> Path:
        """Return the regular file that *location* names in its album, or links to.

        Raises:
            ValueError: If the name is unsafe or names no regular file.
            OSError: If the file cannot be inspected.
        """
        return cls.for_album(location.album_dir).contained_regular_file(location.file)

    @property
    def root(self) -> Path:
        """Return the root every resolved name is contained within."""
        return self._root

    def resolve(self, name: str) -> Path:
        """Return ``name`` resolved under the root, or raise ``ValueError``.

        Structural rejections run before any filesystem touch; then a
        post-``resolve`` ``is_relative_to`` check catches any symlink or
        normalization that escaped the root. Every rejection raises ``ValueError``
        with a lowercase message the handler turns into a one-line error frame.

        This *follows* symlinks (``.resolve()``), so it is the reference for a
        read/write that must reach the file a name points at. To act on the entry
        itself without following it out of the store, use :meth:`contained_child`.

        Raises:
            ValueError: If the resolved path escapes the containment root.
        """
        safe = BareName(name, self._label).value
        resolved = (self._root / safe).resolve()
        if not resolved.is_relative_to(self._root.resolve()):
            raise ValueError(f"{self._label} escapes its root")
        return resolved

    def contained_child(self, name: str) -> Path:
        """Return ``root / name`` as an immediate child, without following it.

        Runs the same :class:`BareName` gate as :meth:`resolve` but never calls
        ``.resolve()``, so a symlink entry is returned as the link itself, not the
        file it points at. The gate forbids separators and traversal, so
        ``root / name`` is always a direct child of the root -- there is no path
        left to escape, hence no post-resolve containment check. Unlinking such a
        child removes the symlink, never its target, so a delete can never reach a
        file outside the store.
        """
        return self._root / BareName(name, self._label).value

    def contained_regular_file(self, name: str) -> Path:
        """Return the regular file that the direct child ``name`` is or links to.

        The name takes the same gate as :meth:`contained_child`, so it can only name
        an entry of the root. A link there was put there by the user, so it is
        followed wherever it points. A directory or an absent file is refused. Any
        other ``OSError`` (a permission or device fault) propagates.

        Raises:
            ValueError: If the name is unsafe or names no regular file.
        """
        file = self.contained_child(name).resolve()
        if not PathStatus.of(file, follow_symlinks=False).is_regular_file:
            raise ValueError(f"no {self._label} {name!r}")
        return file

    def regular_file_size(self, name: str) -> int:
        """Return the byte count of the regular file ``name`` is or links to.

        The name takes the same gate as :meth:`contained_child` before any stat.
        Unlike :meth:`contained_regular_file`, an absent file raises
        ``FileNotFoundError``, so a caller can tell a file deleted out of band from
        a corrupt entry.

        Raises:
            ValueError: If the name is unsafe or names no regular file.
            FileNotFoundError: If the file does not exist.
            OSError: If the file cannot be inspected for another reason.
        """
        info = self.contained_child(name).resolve().lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{self._label} {name!r} is not a regular file")
        return info.st_size

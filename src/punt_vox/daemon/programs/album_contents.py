"""The ``music get`` manifest value objects: one album's name and its ready parts.

:class:`AlbumContents` is what a ``music get`` reply carries -- the album's on-disk
name, a :class:`PartFile` per ready part still on disk, and the names of ready
parts whose files were deleted out of band. Each ``PartFile`` is measured through
a :class:`PartSizes` role: its bare name comes from the on-disk manifest, and the
daemon's role validates it inside the album directory *before* it is stat'd -- a
corrupt or hostile manifest entry bearing a separator or ``..`` can never stat a
file outside the album directory.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_sizes import PartSizes

__all__ = ["AlbumContents", "PartFile"]


@final
@dataclass(frozen=True, slots=True)
class PartFile:
    """One album part on disk: its bare file name and byte count (the get manifest)."""

    name: str
    byte_count: int

    @classmethod
    def measured(cls, sizes: PartSizes, part: Part) -> Self:
        """Return ``part`` sized from disk through ``sizes``.

        The size is read without following a symlink, and only a regular file is
        sized: an entry that is a symlink or directory is corrupt and raises
        ``ValueError`` (the manifest handler turns it into a clean wire error)
        rather than leaking the byte count of whatever the link targets.

        Raises:
            ValueError: If the part name is unsafe or not a regular file.
            FileNotFoundError: If the part file was deleted.
        """
        return cls(part.identity, sizes.regular_file_size(part.identity))


@final
@dataclass(frozen=True, slots=True)
class AlbumContents:
    """An album's on-disk name, its ready parts, and the ready parts gone from disk.

    ``missing`` names ready parts whose files were deleted out of band, so a
    ``music get`` still exports every surviving part and can say which it skipped.
    """

    name: str
    parts: tuple[PartFile, ...]
    missing: tuple[str, ...] = ()

    @classmethod
    def from_album(cls, album: Album, sizes: PartSizes) -> Self:
        """Return the get manifest: the album name, sized parts, and missing parts.

        Only absence (``FileNotFoundError``) marks a part missing; an unsafe name,
        a non-regular file, or any other read fault still raises.

        Raises:
            ValueError: If a part name is unsafe or not a regular file.
            OSError: If a part file cannot be inspected for a reason other than absence.
        """
        parts: list[PartFile] = []
        missing: list[str] = []
        for part in album.ready_parts():
            try:
                parts.append(PartFile.measured(sizes, part))
            except FileNotFoundError:
                missing.append(part.identity)
        return cls(album.locator, tuple(parts), tuple(missing))

    def wire(self) -> dict[str, object]:
        """Return the ``manifest`` reply frame the ``music get`` client parses."""
        return {
            "type": "manifest",
            "album": self.name,
            "parts": [
                {"part": part.name, "bytes": part.byte_count} for part in self.parts
            ],
            "missing": [{"part": name} for name in self.missing],
        }

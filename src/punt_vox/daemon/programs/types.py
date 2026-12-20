"""Types for the album list worker and its wire rows."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["AlbumListRow", "ListRead"]


class AlbumListRow(TypedDict):
    """One album in a program_list reply."""

    id: str
    format: str
    style: str
    vibe: str
    name: str | None  # None means an unnamed, tag-addressed album.
    ready: int
    total: int
    failed: int
    last_failure: str | None  # None when no track failed
    unrecorded: list[str]  # tracks whose manifest write failed, one line each
    error: str | None  # why the manifest could not be read; None when it was
    making: bool  # whether a creation is writing into the album now
    unmade: int  # tracks neither recorded, being made nor lost: a retry makes them
    last_unmade: str | None  # why an outage left the latest one unmade, if known
    created: str


type ListRead = tuple[Album, AlbumListRow | str]

"""``AlbumNames`` -- the catalogue-wide friendly-name map and its inverse.

A *friendly name* is not a per-album property: it must be unique across the whole
catalog so a clicked row resolves back to exactly one album. ``AlbumNames`` builds that
map once from the full catalog: each album's :meth:`AlbumTags.display_title`, which
has no time stamp, is its base name, and when two albums share a base --
two pools of the same ``(style, vibe)`` minted minutes apart -- every colliding album is
suffixed with its short id (``Synthwave (a1b2c3)``) so each row's key cell stays
catalogue-unique. Dropping the timestamp is why they collide; the id suffix is why
click-to-play still resolves the one the user clicked, never its twin.

The map is invertible: :meth:`resolve` maps a clicked row's key cell -- the
album's plain friendly name -- back to its :class:`Album`. The name cell carries
no now-playing marker (which would change its sort key and its identity as the
click key); the table marks that album's row by its colour. Both the scene that
renders the cells and the receive leg that resolves a click build ``AlbumNames``
from the same catalog snapshot, so the names they produce and consume agree.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.music_player.wire import seen

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["AlbumNames"]


@final
class AlbumNames:
    """The catalogue-wide album <-> friendly-name map, built once and invertible."""

    __slots__ = ("_albums", "_by_id")
    _albums: tuple[Album, ...]
    _by_id: dict[AlbumId, str]  # album id -> its unique friendly name

    def __new__(cls, albums: tuple[Album, ...]) -> Self:
        """Create an album names."""
        self = super().__new__(cls)
        self._albums = albums
        self._by_id = cls._assign(albums)
        return self

    @staticmethod
    def _assign(albums: tuple[Album, ...]) -> dict[AlbumId, str]:
        """Return each album's unique friendly name, id-suffixing every collision.

        A base name shared by two or more albums is not unique, so *every* album
        carrying it is suffixed with its short id -- an order-independent rule, so
        an album's name depends only on whether a twin exists, not on catalog
        position. A base owned by one album is left clean.
        """
        bases = {album.id: album.manifest.tags.display_title() for album in albums}
        counts = Counter(bases.values())
        return {
            album_id: base if counts[base] == 1 else f"{base} ({album_id.value})"
            for album_id, base in bases.items()
        }

    def friendly(self, album: Album) -> str:
        """Return the album's unique friendly name (its plain name-cell text)."""
        return self._by_id[album.id]

    def friendly_for_id(self, album_id: AlbumId | None) -> str | None:
        """Return the friendly name of the album ``album_id`` names, or ``None``.

        ``None`` is the absence contract, not a failure: a ``None`` id (nothing
        playing) and an id this catalog does not carry (a radio the catalog names
        to no album) both mean "no row to name". Unlike :meth:`resolve` -- which
        raises on an unknown *name* because a click must resolve -- an unknown id
        here is the ordinary idle/radio case, so it returns ``None``.
        """
        if album_id is None:
            return None
        return self._by_id.get(album_id)

    def resolve(self, anchor: str) -> Album:
        """Return the album whose name cell the clicked ``anchor`` names, or raise.

        ``anchor`` is the ``key_column`` cell of the selected row -- an album's friendly
        name, then what :class:`AlbumTable` hides after it. An anchor that names no
        album is a stale or unknown click and raises (PY-EH-8), so the receive boundary
        drops it rather than playing the wrong album.

        Raises:
            ValueError: If no album matches the requested name.
        """
        name = seen(anchor)
        for album in self._albums:
            if self._by_id[album.id] == name:
                return album
        msg = f"music.play anchor {anchor!r} names no catalogued album"
        raise ValueError(msg)

"""The ``program_select`` wire handler -- replay a Selection by positional/tags.

A replay resolves either from the bare positional -- *id-or-name*, one album
looked up by id and then by saved name -- or by a :class:`TagQuery` over the
``style``/``vibe``/``name`` selectors, driving ``service.replay``. The daemon
animates a tag Selection as a consume-only radio.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.control import CommandOutcome
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_tags import AlbumTags, TagQuery
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler
from punt_vox.daemon.programs.nothing_to_play import NothingToPlay
from punt_vox.daemon.programs.selection import TrackNumber

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["SelectHandler"]


@final
class SelectHandler(ProgramCommandHandler):
    """Handle ``program_select``: replay by id (direct) or by a tag query."""

    __slots__ = ()
    _wire_type = "program_select"

    # None: a tag radio acks without a line; the client's radio marquee fits it.
    def _run(self, msg: dict[str, object], /) -> CommandOutcome | None:
        """Dispatch by request shape: a specific album, the bare play, or a radio.

        The three shapes map to three service methods: an ``album_id`` positional
        replays one album (:meth:`_positional`); a request with no album
        and no ``style``/``vibe``/``name`` selector is the bare ``play`` that
        repeats the last-played album (:meth:`ProgramService.replay_album` with
        no id, which raises when none has played yet). Both play exactly one
        album and name it in the reply. Any selector builds the tag-query radio,
        which plays many and acks without a line. Tags are canonicalized as the
        on-path mints them, so a replay of " trance " matches an album minted as
        "trance".

        ``part`` is the track to start at, counted through what the request
        selects; every shape takes it.
        """
        part = self._opt_int(msg, "part")
        track = None if part is None else TrackNumber(part)
        album_id = self._opt_str(msg, "album_id")
        if album_id is not None:
            album = self._positional(album_id)
            return self._playing(self._service.replay_album(album.id, track))
        query = TagQuery.normalized(
            style=self._opt_str(msg, "style"),
            vibe=self._opt_str(msg, "vibe"),
            name=self._opt_str(msg, "name"),
        )
        if query.is_empty:
            return self._playing(self._service.replay_album(None, track))
        self._service.replay(query, track)
        return None

    def _positional(self, ref: str) -> Album:
        """Return the album the bare positional names, by id or by saved name.

        The ref is trimmed as tags are, so a padded ref names the stored album.

        Raises:
            ValueError: If the ref is blank after trimming ("", "   ") -- that is
                malformed input, never a query that matches the whole catalog --
                or names no album ("no albums match the selection").
        """
        ref = AlbumTags.canonical(ref)
        if not ref:
            msg = "album_id must not be blank"
            raise ValueError(msg)
        album = self._album(ref)
        if album is None:
            raise ValueError(NothingToPlay.for_query(()))
        return album

    @staticmethod
    def _playing(album: Album) -> CommandOutcome:
        """Name *album* by the handle ``list`` shows and ``play`` takes.

        The handle is the album's name, else its id.
        """
        return CommandOutcome.playing(album.manifest.tags.name or album.id.value)

    # None: the ref names no album; the caller raises the "no match" error.
    def _album(self, ref: str) -> Album | None:
        """Return the album ``ref`` names: by id first, then by saved name.

        A non-hex ``ref``, or a well-formed id absent from the catalog, falls
        through to the name lookup, so ``play focus-beats`` never raises a
        hex-validation error.
        """
        catalog = self._service.catalog
        album_id = AlbumId.try_from(ref)
        by_id = None if album_id is None else catalog.by_id(album_id)
        return by_id or catalog.by_name(ref)

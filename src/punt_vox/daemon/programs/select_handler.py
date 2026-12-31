"""The ``program_select`` wire handler -- replay a Selection by positional/tags.

A replay resolves either from one word -- an id, a name, a style or a mood, in
that order -- or by a :class:`TagQuery` over the ``style``/``vibe``/``name``
selectors, driving ``service.replay``. The daemon animates a tag Selection as a
consume-only radio.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.control import CommandOutcome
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

        An ``album_id`` is one word for what to play (:meth:`_named`); a request
        with no album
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
            return self._named(album_id, track)
        query = TagQuery.normalized(
            style=self._opt_str(msg, "style"),
            vibe=self._opt_str(msg, "vibe"),
            name=self._opt_str(msg, "name"),
        )
        if query.is_empty:
            return self._playing(self._service.replay_album(None, track))
        self._service.replay(query, track)
        return None

    # None: the word is a tag, and a tag radio acks without a line.
    def _named(self, ref: str, track: TrackNumber | None) -> CommandOutcome | None:
        """Play what one word names: an id, a name, a style or a mood, in that order.

        The ref is trimmed as tags are, so a padded ref names the stored album.

        Raises:
            ValueError: If the ref is blank after trimming ("", "   ") -- that is
                malformed input, never a query that matches the whole catalog --
                or names nothing ("no albums match the selection").
        """
        ref = AlbumTags.canonical(ref)
        if not ref:
            msg = "album_id must not be blank"
            raise ValueError(msg)
        album = self._service.catalog.find(ref)
        if album is not None:
            return self._playing(self._service.replay_album(album.id, track))
        self._service.replay(self._tagged(ref), track)
        return None

    def _tagged(self, word: str) -> TagQuery:
        """Return the query for the albums of style ``word``, else of that mood.

        Raises:
            ValueError: If no album has the tag.
        """
        mood = TagQuery(vibe=word)
        # A word with no usable text is an empty mood, which is not a tag.
        queries = [TagQuery(style=word), *([mood] if mood.vibe else [])]
        for query in queries:
            if self._service.catalog.by_tags(query):
                return query
        raise ValueError(NothingToPlay.for_query(()))

    @staticmethod
    def _playing(album: Album) -> CommandOutcome:
        """Name *album* by the handle ``list`` shows and ``play`` takes.

        The handle is the album's name, else its id.
        """
        return CommandOutcome.playing(album.manifest.tags.name or album.id.value)

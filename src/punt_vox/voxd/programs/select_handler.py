"""The ``program_select`` wire handler -- replay a Selection by positional/tags.

Replaces the name-addressed play/loop handlers: a replay resolves either from
the bare positional -- *id-or-name*: a catalogued album id is a direct lookup,
anything else is the curated-name radio -- or by a :class:`TagQuery` over the
``style``/``vibe``/``name`` selectors, driving ``service.replay``. The daemon
animates the resulting Selection as a consume-only radio.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.types_programs.control import CommandOutcome
from punt_vox.voxd.programs.album_id import AlbumId
from punt_vox.voxd.programs.album_tags import AlbumTags, TagQuery
from punt_vox.voxd.programs.command_handler import ProgramCommandHandler

if TYPE_CHECKING:
    from punt_vox.voxd.programs.catalog import Album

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
        replays one album (:meth:`_replay_positional`); a request with no album
        and no ``style``/``vibe``/``name`` selector is the bare ``play`` that
        repeats the last-played album (:meth:`ProgramService.replay_album` with
        no id, which raises when none has played yet). Both play exactly one
        album and name it in the reply. Any selector builds the tag-query radio,
        which plays many and acks without a line. Tags are canonicalized as the
        on-path mints them, so a replay of " trance " matches an album minted as
        "trance".
        """
        album_id = self._opt_str(msg, "album_id")
        if album_id is not None:
            return self._replay_positional(album_id)
        query = TagQuery.normalized(
            style=self._opt_str(msg, "style"),
            vibe=self._opt_str(msg, "vibe"),
            name=self._opt_str(msg, "name"),
        )
        if query.is_empty:
            return self._playing(self._service.replay_album(None))
        self._service.replay(query)
        return None

    def _replay_positional(self, ref: str) -> CommandOutcome:
        """Replay what the bare positional names and say which album plays.

        A well-formed id that names a catalogued album replays that one album
        directly, so a known-but-empty album still reports "no playable tracks
        yet". Any other ref -- a non-hex string, or a hex string naming no album
        -- resolves as the curated-name radio, so ``play focus-beats`` plays the
        saved-name pool instead of raising a hex-validation error. Names
        are unique, so either way one album plays, and the reply names it rather
        than leaving the client to describe a play-everything radio.

        The ref is trimmed as tags are, so a padded ref names the stored album. A
        positional that is blank after trimming ("", "   ") is malformed input,
        not a name: it is rejected so it cannot collapse into a blank-name query
        that resolves nothing and unions the whole catalog into an accidental
        play-everything radio. Absence of the field (``None``, handled by the
        caller) is the only legitimate "no specific album -> union radio" path.
        """
        ref = AlbumTags.canonical(ref)
        if not ref:
            msg = "album_id must not be blank"
            raise ValueError(msg)
        album = self._catalogued(ref)
        if album is None:
            self._service.replay(TagQuery.normalized(style=None, vibe=None, name=ref))
            return CommandOutcome.playing(ref)
        return self._playing(self._service.replay_album(album.id))

    @staticmethod
    def _playing(album: Album) -> CommandOutcome:
        """Name *album* by the handle ``list`` shows and ``play`` takes.

        The handle is the album's name, else its id.
        """
        return CommandOutcome.playing(album.manifest.tags.name or album.id.value)

    def _catalogued(self, ref: str) -> Album | None:
        """Return the catalogued album ``ref`` names, or ``None`` for a name/miss.

        A non-hex ``ref`` or a well-formed id absent from the catalog both mean
        "not a direct album" -- the caller falls through to the curated-name
        radio -- so neither is an error here (the id-or-name positional).
        """
        album_id = AlbumId.try_from(ref)
        return None if album_id is None else self._service.catalog.by_id(album_id)

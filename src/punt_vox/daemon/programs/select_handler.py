"""The ``program_play`` wire handler -- play a saved program, or the last one again.

One word says what to play: an id, a name, a style or a mood, in that order. A
style or a mood plays every album that has it, as one consume-only radio.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.control import CommandOutcome
from punt_vox.daemon.programs.album_tags import AlbumTags, TagQuery
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler
from punt_vox.daemon.programs.selection import Selection, TrackNumber

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayHandler"]


@final
class PlayHandler(ProgramCommandHandler):
    """Handle ``program_play``: play what one word names, or the last album."""

    __slots__ = ()
    _wire_type = "program_play"

    def _run(self, msg: dict[str, object], /) -> CommandOutcome:
        """Play the album or the radio that the request names.

        A request that names nothing is the bare ``play``, which repeats the
        last-played album and raises when none has played yet. ``part`` is the
        track to start at, counted through what the request selects.
        """
        part = self._opt_int(msg, "part")
        track = None if part is None else TrackNumber(part)
        word = self._opt_str(msg, "program")
        if word is None:
            return self._playing(self._service.replay_album(None, track))
        return self._named(word, track)

    def _named(self, word: str, track: TrackNumber | None) -> CommandOutcome:
        """Play what ``word`` names, trimmed as the stored names and tags are.

        A radio plays many albums, so its reply has no line of its own.

        Raises:
            ValueError: If the word is blank after trimming -- that is malformed
                input, never a query that matches the whole catalog -- or names
                nothing.
        """
        word = AlbumTags.canonical(word)
        if not word:
            msg = "program must not be blank"
            raise ValueError(msg)
        album = self._service.catalog.find(word)
        if album is not None:
            return self._playing(self._service.replay_album(album.id, track))
        query, albums = self._tagged(word)
        self._service.replay(query, track)
        playing = (match for match in albums if Selection.live([match]))
        styles = {match.manifest.tags.style for match in playing}
        style = styles.pop() if len(styles) == 1 else None
        return CommandOutcome(applied=True, message="", style=style)

    def _tagged(self, word: str) -> tuple[TagQuery, tuple[Album, ...]]:
        """Return the query and the albums of style ``word``, else of that mood.

        Raises:
            ValueError: If no album has the tag.
        """
        mood = TagQuery(vibe=word)
        # A word with no usable text is an empty mood, which is not a tag.
        queries = [TagQuery(style=word), *([mood] if mood.vibe else [])]
        for query in queries:
            if albums := self._service.catalog.by_tags(query):
                return query, albums
        msg = f"no program has the id, name, style or mood {word!r}"
        raise ValueError(msg)

    @staticmethod
    def _playing(album: Album) -> CommandOutcome:
        """Name *album* by the handle ``list`` shows and ``play`` takes.

        The handle is the album's name, else its id.
        """
        tags = album.manifest.tags
        return CommandOutcome.playing(tags.name or album.id.value, tags.style)

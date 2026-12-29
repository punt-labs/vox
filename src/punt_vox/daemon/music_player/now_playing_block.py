"""``NowPlayingBlock`` -- the two lines at the top of the window.

The first line is the name of the track and the second is its album and its place in
it. Until the album's tracks have been read, and for a track that has left its album,
the first line is the album. With nothing playing they invite the user to pick an album
and say how many there are, or, when there is none, to ask Vox to create one.

Both lines are always there and each keeps its height, so starting or stopping
playback changes their words and moves nothing below them. It also keeps the
elements the same from one render to the next, which is what lets a track change be
sent as a patch instead of a whole new scene.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final

from punt_lux.wire.model import MarkdownElement, TextElement

from punt_vox.daemon.music_player.one_line import OneLine

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.music_player.window_size import WindowSize
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["HeadingText", "NowPlayingBlock"]

_TITLE_ID: Final = "music.now.album"
_DETAIL_ID: Final = "music.now.position"
_IDLE_TITLE: Final = "Choose your vibe"
_EMPTY_TITLE: Final = "No albums yet"
_EMPTY_DETAIL: Final = "Ask Vox to create one."
_NO_POSITION: Final = "A track no longer in the album"
# The room for the title in the column beside the cover, in hundredths of its letter
# size, and the same for the smaller letters of the line under it.
_TITLE_ROOM: Final = 1350
_DETAIL_ROOM: Final = 1700
_COLUMN: Final = (
    215  # the lux units that such a column has; in fewer there is less room
)
_BETWEEN: Final = "  \N{MIDDLE DOT}  "


@final
@dataclass(frozen=True, slots=True)
class HeadingText:
    """A line of text that markdown paints as one inert heading of fixed height.

    An album name is agent- or user-influenced. Put raw behind ``### `` it could
    forge a second heading through a newline, or add emphasis, a link or HTML. Its
    length matters too: a heading that wrapped would push the controls below it
    down. So line breaks become spaces, every punctuation character is escaped, and
    a line wider than ``room`` ends in an ellipsis with the whole line in the
    tooltip.
    """

    # Every ASCII punctuation character CommonMark lets a backslash escape.
    PUNCTUATION: ClassVar[frozenset[str]] = frozenset(
        "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
    )

    # Levels one and two are painted with a rule under them, so the title is a
    # level three heading at a level one size. Lux takes all six levels at once.
    _SIZES: ClassVar[tuple[float, ...]] = (1.28,) * 6

    line: OneLine
    room: int  # in hundredths of the letter size

    def element(self, element_id: str) -> dict[str, object]:
        """Return the heading element; the tooltip always holds the whole line."""
        element = MarkdownElement(
            id=element_id, content=f"### {self.escaped}", tooltip=self.line.text
        ).to_dict()
        return element | {"sizes": {"header_size_factors": list(self._SIZES)}}

    @property
    def escaped(self) -> str:
        """Return the shortened line with every markdown character made literal."""
        return "".join(
            f"\\{char}" if char in self.PUNCTUATION else char
            for char in self.line.within(self.room)
        )


@final
@dataclass(frozen=True, slots=True)
class NowPlayingBlock:
    """Project the active source onto the title and the line under it."""

    view: PlayerView
    albums: tuple[Album, ...]
    track: TrackDetails | None  # None when no single track is known
    size: WindowSize

    def elements(self) -> list[dict[str, object]]:
        """Return the title and the dimmer line under it, always both."""
        return [
            HeadingText(OneLine(self._title()), self._part_of(_TITLE_ROOM)).element(
                _TITLE_ID
            ),
            self._second_line(),
        ]

    def _second_line(self) -> dict[str, object]:
        """Return the line under the title, which never takes a second one.

        A long album name is cut and its place in the album is not. Where not even
        the start of the name fits, it goes. The tooltip then holds the whole line.
        """
        room = self._part_of(_DETAIL_ROOM)
        whole = self._detail()
        shown = OneLine(whole).within(room)
        if self.track is not None and self.view.source is not None:
            album, place = OneLine(self.view.source.name), f"{_BETWEEN}{whole}"
            name = album.within(room - OneLine(place).width)
            shown = f"{name}{place}" if name != OneLine.ELLIPSIS else shown
            whole = f"{album.text}{place}"
        return TextElement(
            id=_DETAIL_ID,
            content=shown,
            style="caption",
            tooltip=whole if shown != whole else "",
        ).to_dict()

    def _part_of(self, room: int) -> int:
        """Return as much of ``room`` as the column has at this width and text size."""
        units = self.size.column / self.size.text_scale
        return int(room * min(1, units / _COLUMN))

    def _title(self) -> str:
        """Return the name of what plays, or the words for when nothing does."""
        if self.track is not None:
            return self.track.title
        if self.view.source is not None:
            return self.view.source.name
        return _IDLE_TITLE if self.albums else _EMPTY_TITLE

    def _detail(self) -> str:
        """Return the place in the album, the number of albums, or how to get one."""
        if (cursor := self.view.now_playing) is not None:
            return f"{cursor.index} of {cursor.of}"
        if self.view.unlisted:
            return _NO_POSITION
        if not self.albums:
            return _EMPTY_DETAIL
        count = len(self.albums)
        return "1 album" if count == 1 else f"{count} albums"

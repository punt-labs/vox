"""``NowPlayingBlock`` -- the two lines at the top of the window.

The first line says what plays and the second says where in it playback is. With
nothing playing they invite the user to pick an album and say how many there are.

Both lines are always there and each keeps its height, so starting or stopping
playback changes their words and moves nothing below them. It also keeps the
elements the same from one render to the next, which is what lets a track change be
sent as a patch instead of a whole new scene.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final

from punt_lux.wire.model import MarkdownElement, TextElement

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["HeadingText", "NowPlayingBlock"]

_TITLE_ID: Final = "music.now.album"
_DETAIL_ID: Final = "music.now.position"
_IDLE_TITLE: Final = "Choose your vibe"
_EMPTY_CATALOG: Final = "No albums yet. Ask for some music to make the first one."
_NO_POSITION: Final = "A track no longer in the album"
# How much of a title stays on one line at the window's default width, across the whole
# window and in the room beside a cover. Beside a cover a title in wide capitals can
# still wrap; a limit that allowed for them would cut most ordinary names in half.
_TITLE_LIMIT: Final = 48
_TITLE_LIMIT_BESIDE_COVER: Final = 24


@final
@dataclass(frozen=True, slots=True)
class HeadingText:
    """A line of text that markdown paints as one inert heading of fixed height.

    An album name is agent- or user-influenced. Put raw behind ``### `` it could
    forge a second heading through a newline, or add emphasis, a link or HTML. Its
    length matters too: a heading that wrapped would push the controls below it
    down. So line breaks become spaces, every punctuation character is escaped, and
    a line longer than ``limit`` ends in an ellipsis with the whole line in the
    tooltip.
    """

    # Every ASCII punctuation character CommonMark lets a backslash escape.
    PUNCTUATION: ClassVar[frozenset[str]] = frozenset(
        "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
    )

    # Levels one and two are painted with a rule under them, so the title is a
    # level three heading at a level one size. Lux takes all six levels at once.
    _SIZES: ClassVar[tuple[float, ...]] = (1.28,) * 6

    raw: str
    limit: int

    def element(self, element_id: str) -> dict[str, object]:
        """Return the heading element; the tooltip always holds the whole line."""
        element = MarkdownElement(
            id=element_id, content=f"### {self.escaped}", tooltip=self.line
        ).to_dict()
        return element | {"sizes": {"header_size_factors": list(self._SIZES)}}

    @property
    def line(self) -> str:
        """Return the text on one line, whatever breaks it carried."""
        return " ".join(self.raw.splitlines())

    @property
    def escaped(self) -> str:
        """Return the shortened line with every markdown character made literal."""
        return "".join(
            f"\\{char}" if char in self.PUNCTUATION else char for char in self._short
        )

    @property
    def _short(self) -> str:
        """Return the line cut to ``limit`` characters, the last one an ellipsis."""
        if len(self.line) <= self.limit:
            return self.line
        return f"{self.line[: self.limit - 1].rstrip()}…"


@final
@dataclass(frozen=True, slots=True)
class NowPlayingBlock:
    """Project the active source onto the title and the line under it."""

    view: PlayerView
    albums: tuple[Album, ...]

    def elements(self) -> list[dict[str, object]]:
        """Return the title and the dimmer line under it, always both."""
        return [
            HeadingText(self._title(), self._limit()).element(_TITLE_ID),
            TextElement(
                id=_DETAIL_ID, content=self._detail(), style="caption"
            ).to_dict(),
        ]

    def _limit(self) -> int:
        """Return how many characters of the title fit on its line."""
        return _TITLE_LIMIT if self.view.cover is None else _TITLE_LIMIT_BESIDE_COVER

    def _title(self) -> str:
        """Return the name of what plays, or the idle invitation."""
        source = self.view.source
        return _IDLE_TITLE if source is None else source.name

    def _detail(self) -> str:
        """Return the position in the album, or how many albums there are."""
        if (cursor := self.view.now_playing) is not None:
            return f"{cursor.index} of {cursor.of}"
        if self.view.unlisted:
            return _NO_POSITION
        if not self.albums:
            return _EMPTY_CATALOG
        count = len(self.albums)
        return "1 album" if count == 1 else f"{count} albums"

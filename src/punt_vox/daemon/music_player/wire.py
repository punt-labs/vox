"""The names the window and voxd use to talk to each other through lux.

The elements publish with them and :class:`LuxSubscription` subscribes and decodes
with them, so a rename can never leave one side behind.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Self, final
from urllib.parse import quote, unquote

from punt_vox.daemon.programs.album_id import AlbumId

__all__ = [
    "ANCHOR_KEY",
    "CONTROL_KEY",
    "ROW_EVENT",
    "TAB_KEY",
    "MusicTab",
    "MusicTopic",
    "TrackRow",
    "TransportControl",
    "seen",
    "unseen",
]


class MusicTopic(StrEnum):
    """The lux pub-sub topics the window publishes and voxd subscribes to.

    Each carries what was clicked in its payload: ``PLAY`` the album row and ``TRACK``
    the track row, under :data:`ANCHOR_KEY`, ``CONTROL`` the transport control, under
    :data:`CONTROL_KEY`, and ``TAB`` the tab, under :data:`TAB_KEY`.
    """

    PLAY = "music.play"
    TRACK = "music.track"
    CONTROL = "music.control"
    TAB = "music.tab"


class TransportControl(StrEnum):
    """The controls and the settings, named by what a click on each one does."""

    PREV = "prev"
    PAUSE = "pause"
    RESUME = "resume"
    NEXT = "next"
    BACK = "back"
    FORWARD = "forward"
    SHUFFLE_ON = "shuffle_on"
    SHUFFLE_OFF = "shuffle_off"
    REPEAT_ON = "repeat_on"
    REPEAT_OFF = "repeat_off"
    SLOWER = "slower"
    NORMAL_SPEED = "normal_speed"
    FASTER = "faster"


class MusicTab(StrEnum):
    """The window's tabs by id; the Music tab is always there and leftmost."""

    MUSIC = "music"
    PLAYING = "playing"


ANCHOR_KEY: Final = "anchor"
"""The payload key holding the clicked row's ``key_column`` cell."""

CONTROL_KEY: Final = "value"
"""The ``music.control`` payload key holding the clicked region's id."""

TAB_KEY: Final = "tab_id"
"""The ``music.tab`` payload key holding the clicked tab's id."""

ROW_EVENT: Final = "row_selection_changed"
"""What lux calls a click on a row that was not selected before."""

# ImGui draws the label of a row up to two number signs, and makes a fitted column no
# wider than that. The carriage return has no width, and sorts before all a name holds.
_HIDDEN: Final = "\r##"


def unseen(text: str) -> str:
    """Return an end for a row's key that carries ``text`` and that nobody sees.

    Lux hides it only in the first column, aligned left, of a table with row selection.
    """
    return _HIDDEN + text


def seen(key: str) -> str:
    """Return the part of a row's key that the user sees."""
    return key.partition(_HIDDEN)[0]


@final
@dataclass(frozen=True, slots=True)
class TrackRow:
    """The track that one row of the Playing tab shows.

    The row's key names the track, so a click plays what the user saw even when
    the album, its tracks or voxd itself has changed since the row was drawn.
    """

    album: AlbumId
    file: str

    def key(self, number: int, clicks: int) -> str:
        """Return the row's key cell, which shows ``number`` and nothing else.

        ``clicks`` makes it a new key after every click, as for the album rows.
        """
        file = quote(self.file, safe="", errors="surrogatepass")
        return f"{number}{unseen(f'{clicks}/{self.album}/{file}')}"

    @classmethod
    def of_key(cls, key: str) -> Self:
        """Return the track that a clicked row's key names.

        Raises:
            ValueError: If the key is not one that :meth:`key` made.
        """
        _, album, file = key.partition(_HIDDEN)[2].split("/")
        return cls(AlbumId(album), unquote(file, errors="surrogatepass"))

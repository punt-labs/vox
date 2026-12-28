"""The names the window and voxd use to talk to each other through lux.

The elements publish with them and :class:`LuxSubscription` subscribes and decodes
with them, so a rename can never leave one side behind.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Self, final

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
    """The transport controls, named by what a click on each one does."""

    PREV = "prev"
    PAUSE = "pause"
    RESUME = "resume"
    NEXT = "next"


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

# Two characters that both draw nothing, for the two digits, and the way back.
_BLANKS: Final = str.maketrans({"0": " ", "1": "\N{NO-BREAK SPACE}"})
_DIGITS: Final = str.maketrans({" ": "0", "\N{NO-BREAK SPACE}": "1"})
_END: Final = "\r"  # draws nothing, and sorts before all that a name holds


def unseen(digits: str) -> str:
    """Return binary ``digits`` as text that a cell can carry and nobody sees."""
    return _END + digits.translate(_BLANKS)


@final
@dataclass(frozen=True, slots=True)
class TrackRow:
    """The track that one row of the Playing tab shows.

    The row's key spells out the track, so a click plays what the user saw even when
    the album, its tracks or voxd itself has changed since the row was drawn.
    """

    album: AlbumId
    file: str

    def key(self, number: int, clicks: int) -> str:
        """Return the row's key cell, which shows ``number`` and nothing else.

        ``clicks`` makes it a new key after every click, as for the album rows.
        """
        name = f"{self.album}/{self.file}".encode(errors="surrogatepass")
        digits = "".join(f"{byte:08b}" for byte in name)
        return f"{number}{unseen(digits)}{unseen(f'{clicks:b}')}"

    @classmethod
    def of_key(cls, key: str) -> Self:
        """Return the track that a clicked row's key spells out.

        Raises:
            ValueError: If the key is not one that :meth:`key` made.
        """
        _, blanks, _ = key.split(_END)
        digits = blanks.translate(_DIGITS)
        name = bytes(int(digits[at : at + 8], 2) for at in range(0, len(digits), 8))
        album, _, file = name.decode(errors="surrogatepass").partition("/")
        return cls(AlbumId(album), file)

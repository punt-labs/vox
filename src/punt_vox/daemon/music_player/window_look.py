"""``WindowLook`` -- what the user's lux decides about the Music window.

Lux paints a text of its own in the colours of the user's theme. A drawing, and a
table's cell that is to stand out or step back, need a colour from here, and one that
reads well on a dark window cannot be seen on a light one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, final

from punt_vox.daemon.music_player.window_size import WindowSize

if TYPE_CHECKING:
    from punt_lux.wire.operations import ThemeName

__all__ = ["PALETTES", "Palette", "WindowLook"]


@final
@dataclass(frozen=True, slots=True)
class Palette:
    """Every colour of the window that lux does not choose, for one theme."""

    ink: str  # the icons, the square of the play button and the played part of the bar
    sign: str  # the sign on the play button
    off: str  # an icon that does nothing, and the times when no one knows them
    quiet: str  # shuffle or repeat that is off, and the signs beside the speed
    faint: str  # such a sign at the end of the speeds
    off_square: str  # the play button when it does nothing
    off_sign: str
    rest: str  # of the bar, which is still to be played
    name: str  # of an album or a track in a table
    detail: str  # what goes with a name, the times and the speed
    cover_square: str  # what is in the place of a cover that there is not
    cover_border: str
    cover_note: str
    current_text: str  # the row of what plays
    current_row: str

    @property
    def current(self) -> dict[str, str]:
        """Return the style of each cell in the row of what plays."""
        return {"color": self.current_text, "bg": self.current_row}


PALETTES: Final[dict[ThemeName, Palette]] = {
    "dark": Palette(
        ink="#FFFFFF",
        sign="#1C1C1C",
        off="#4A4A4A",
        quiet="#7A7A7A",
        faint="#3A3A3A",
        off_square="#3A3A3A",
        off_sign="#7A7A7A",
        rest="#3A3A3A",
        name="#B4B4B4",
        detail="#9A9A9A",
        cover_square="#262626",
        cover_border="#3A3A3A",
        cover_note="#6A6A6A",
        current_text="#FFFFFF",
        current_row="#3A3A3A",
    ),
    "light": Palette(
        ink="#1C1C1C",
        sign="#FFFFFF",
        off="#BDBDBD",
        quiet="#858585",
        faint="#D4D4D4",
        off_square="#E0E0E0",
        off_sign="#A8A8A8",
        rest="#D4D4D4",
        name="#3A3A3A",
        detail="#6A6A6A",
        cover_square="#EFEFEF",
        cover_border="#D0D0D0",
        cover_note="#ABABAB",
        current_text="#111111",
        current_row="#E2E2E2",
    ),
}


@final
@dataclass(frozen=True, slots=True)
class WindowLook:
    """The size of the window and its colours; lux's defaults until it was asked."""

    size: WindowSize = field(default_factory=WindowSize)
    palette: Palette = PALETTES["dark"]

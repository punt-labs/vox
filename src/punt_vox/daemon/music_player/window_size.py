"""``WindowSize`` -- how much room the Music window has, and what lux enlarges."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final, final

__all__ = ["WINDOW_WIDTH", "WindowSize"]

WINDOW_WIDTH: Final = 688  # what the window opens at, its frame included


@final
@dataclass(frozen=True, slots=True)
class WindowSize:
    """The width of the window, and how many pixels lux makes of one of its units."""

    # What lux leaves from the edge of a window to what is in it, in its own units.
    _MARGIN: ClassVar[int] = 13
    # The three controls still stand side by side in a column half as wide.
    _LEAST: ClassVar[int] = 220

    # The user's text size, as a multiple of lux's default one, times the scale of the
    # desktop: lux enlarges a drawing by both.
    text_scale: float = 1.0
    width: int = WINDOW_WIDTH

    @property
    def room(self) -> int:
        """Return the pixels between the margins, which grow with the text."""
        return max(self._LEAST, self.width - 2 * round(self._MARGIN * self.text_scale))

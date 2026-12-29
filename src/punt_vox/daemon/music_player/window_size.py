"""``WindowSize`` -- how much room the Music window has, and what lux enlarges."""

from __future__ import annotations

import math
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
    _LEAST: ClassVar[int] = 220
    _BESIDE: ClassVar[int] = 6  # what lux takes from each of two columns, likewise

    # The user's text size, as a multiple of lux's default one, times the scale of the
    # desktop: lux enlarges a drawing by both.
    text_scale: float = 1.0
    width: int = WINDOW_WIDTH

    @property
    def room(self) -> int:
        """Return the pixels between the margins, which grow with the text."""
        return max(self._LEAST, self.width - 2 * round(self._MARGIN * self.text_scale))

    @property
    def column(self) -> float:
        """Return the pixels in each of the two equal columns that share the room."""
        return self.room / 2 - round(self._BESIDE * self.text_scale)

    def units(self, pixels: float) -> int:
        """Return the whole lux units that hold ``pixels``; lux takes no others."""
        return math.ceil(pixels / self.text_scale)

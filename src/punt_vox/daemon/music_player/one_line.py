"""``OneLine`` -- untrusted text cut to the width of one painted line.

A line that wrapped would push down everything below it, and Lux tells nobody how
wide it painted a text. So the width is estimated from the widths of the letters in
Inter, the font Lux paints with.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final, final

__all__ = ["STATUS_ROOM", "OneLine"]

# The room for the line under the tabs at the width the window opens at and the larger
# of the two text sizes it was designed for.
STATUS_ROOM: Final = 3800


@final
@dataclass(frozen=True, slots=True)
class OneLine:
    """A text without line breaks, and its width in hundredths of the letter size."""

    ELLIPSIS: ClassVar[str] = "…"

    raw: str

    # Rounded up to the next 5.
    _LETTERS: ClassVar[dict[int, str]] = {
        25: "ijl",
        30: " !',.:I",
        35: ";`t|",
        40: "()/[\\]fr",
        45: "1{}",
        50: '"-^_',
        55: "*?ksx",
        60: "7FJLacehnouvyz",
        65: "#$&02345689EPRSTZbdgpq",
        70: "+<=>ABKVXY~",
        75: "CDGHU",
        80: "NOQ",
        85: "w",
        90: "m",
        95: "M",
    }
    _WIDTHS: ClassVar[dict[str, int]] = {
        letter: width for width, letters in _LETTERS.items() for letter in letters
    }
    _WIDEST: ClassVar[int] = 100  # W, and every letter the table does not have

    @property
    def text(self) -> str:
        """Return the whole text on one line, whatever breaks it carried."""
        return " ".join(self.raw.splitlines())

    @property
    def width(self) -> int:
        """Return how wide the whole text is."""
        return sum(self._WIDTHS.get(letter, self._WIDEST) for letter in self.text)

    def within(self, room: int) -> str:
        """Return the text, or as much of its start as fits before an ellipsis."""
        if self.width <= room:
            return self.text
        left = room - self._WIDEST
        for end, letter in enumerate(self.text):
            left -= self._WIDTHS.get(letter, self._WIDEST)
            if left < 0:
                return f"{self.text[:end].rstrip()}{self.ELLIPSIS}"
        return self.text

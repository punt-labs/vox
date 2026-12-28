"""``DesignCanvas`` -- draw commands given in the pixels of the approved design.

The design was drawn at Jim's text size. Lux multiplies every length in a drawing by
the text size the user chose over its default one, so a length goes to lux divided by
that much, and nothing may scale it again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final, final

__all__ = ["DesignCanvas", "DrawCommand"]

# The default text size over the one of the design, in points.
_UNITS_PER_PIXEL: Final = 10.5 / 15.4

type _Point = tuple[float, float]
# One lux draw command; its fields differ by command, so it stays a wire dict.
type DrawCommand = dict[str, object]


@final
@dataclass(frozen=True, slots=True)
class DesignCanvas:
    """Draw on a canvas that starts ``top`` lux units below the design's own."""

    # How wide each letter of a time or a speed is, over the height of its line.
    _ADVANCES: ClassVar[dict[str, float]] = {
        **dict(zip("01234", (0.522, 0.335, 0.503, 0.51, 0.534), strict=True)),
        **dict(zip("56789", (0.503, 0.513, 0.467, 0.512, 0.513), strict=True)),
        ":": 0.238,
        ".": 0.238,
        "x": 0.451,
    }
    _LINE: ClassVar[float] = 15.4 * 96 / 72  # the height of a line in the design

    top: int = 0

    def point(self, at: _Point) -> list[float]:
        """Return a place in the design as lux wants it."""
        x, y = at
        return [
            round(x * _UNITS_PER_PIXEL, 3),
            round(y * _UNITS_PER_PIXEL - self.top, 3),
        ]

    def rect(self, low: _Point, high: _Point, color: str) -> DrawCommand:
        """Return a filled rectangle."""
        return {
            "cmd": "rect",
            "min": self.point(low),
            "max": self.point(high),
            "color": color,
            "filled": True,
        }

    def triangle(
        self, base: float, tip: float, middle: float, half: float, color: str
    ) -> DrawCommand:
        """Return a triangle from its upright side at ``base`` to its ``tip``."""
        return {
            "cmd": "triangle",
            "p1": self.point((base, middle - half)),
            "p2": self.point((base, middle + half)),
            "p3": self.point((tip, middle)),
            "color": color,
            "filled": True,
        }

    def text(self, at: _Point, words: str, color: str) -> DrawCommand:
        """Return ``words`` with their top left corner at ``at``."""
        return {"cmd": "text", "pos": self.point(at), "text": words, "color": color}

    @classmethod
    def width_of(cls, digits: str) -> float:
        """Return how wide a time or a speed is drawn, in design pixels."""
        return cls._LINE * sum(cls._ADVANCES[letter] for letter in digits)

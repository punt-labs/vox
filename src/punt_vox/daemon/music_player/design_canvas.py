"""``DesignCanvas`` -- draw commands given in the pixels of the approved design.

Lux multiplies every length in a drawing by its text size over the default one, so a
length goes to lux divided by that much and comes out on the screen as it is in the
design, whatever text size the user chose. Only the texts follow the user's choice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["DesignCanvas", "DrawCommand"]

type _Point = tuple[float, float]
# One lux draw command; its fields differ by command, so it stays a wire dict.
type DrawCommand = dict[str, object]


@final
@dataclass(frozen=True, slots=True)
class DesignCanvas:
    """Draw on a canvas that starts ``top`` lux units below the design's own.

    ``text_scale`` is the user's text size as a multiple of lux's default one.
    """

    # How wide each letter of a time, a skip or a speed is, over the height of its line.
    _ADVANCES: ClassVar[dict[str, float]] = {
        **dict(zip("01234", (0.522, 0.335, 0.503, 0.51, 0.534), strict=True)),
        **dict(zip("56789", (0.503, 0.513, 0.467, 0.512, 0.513), strict=True)),
        ":": 0.238,
        ".": 0.238,
        "x": 0.451,
        "+": 0.547,
        "-": 0.38,
        "s": 0.436,
    }
    # How high a line of text is at the default size, and how far down its middle is.
    _LINE: ClassVar[float] = 14
    _LINE_MIDDLE: ClassVar[float] = 7.5

    text_scale: float
    top: int = 0

    def point(self, at: _Point) -> list[float]:
        """Return a place in the design as lux wants it."""
        x, y = at
        return [
            round(x / self.text_scale, 3),
            round(y / self.text_scale - self.top, 3),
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

    def circle(self, middle: _Point, radius: float, color: str) -> DrawCommand:
        """Return a filled circle."""
        return {
            "cmd": "circle",
            "center": self.point(middle),
            "radius": round(radius / self.text_scale, 3),
            "color": color,
            "filled": True,
        }

    def line(
        self, through: Sequence[_Point], thickness: float, color: str
    ) -> DrawCommand:
        """Return a line ``through`` two or more points."""
        return {
            "cmd": "polyline",
            "points": [self.point(at) for at in through],
            "color": color,
            "thickness": round(thickness / self.text_scale, 3),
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

    def text_around(self, middle: _Point, digits: str, color: str) -> DrawCommand:
        """Return a time, a skip or a speed with its middle at ``middle``."""
        x, y = middle
        left = x - self.width_of(digits) / 2
        return self.text((left, y - self._LINE_MIDDLE * self.text_scale), digits, color)

    def width_of(self, digits: str) -> float:
        """Return how wide a time, a skip or a speed is drawn, in pixels."""
        advance = sum(self._ADVANCES[letter] for letter in digits)
        return self._LINE * self.text_scale * advance

"""``ControlsPlace`` -- where the approved design puts the bar and the controls.

They stand in the column beside the cover. All numbers are pixels on the screen, from
the top left corner of the area under the two lines of text. At the text size of the
design they are the design's. At any other the heights stay the same, and the bar and
the controls spread over the room that the margins of lux leave in the window.

The design has two lines of controls. A window too narrow for the skips beside the play
button has four: the skips, the two switches and the speed each have one of their own.
In a still narrower one Previous, play and Next shrink before they would touch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final

from punt_vox.daemon.music_player.design_canvas import DesignCanvas

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.window_size import WindowSize

__all__ = ["ControlsPlace"]


@final
@dataclass(frozen=True, slots=True)
class ControlsPlace:
    """The places of the bar, the two times, the controls and the speed.

    The bar and the controls are two drawings, because the bar changes every second
    and a click must not land on a control that is just being replaced.
    ``drawing_width``, ``bar_height`` and ``controls_height`` are the sizes of the two
    in lux units, which differ with the user's text size.
    """

    bar: ClassVar[float] = 26  # the top of the bar
    middle: ClassVar[float] = 108  # the line through the middle of the controls
    _BAR_ROOM: ClassVar[float] = 62  # how high the drawing of the bar is
    _CONTROLS_ROOM: ClassVar[float] = 137  # the same of the controls
    _LOWER: ClassVar[float] = 182  # the line under the play button
    _LINE: ClassVar[float] = 52  # from there to the next one, in a narrow window
    _GAP: ClassVar[int] = 6  # what lux leaves between two elements, in its own units
    # The least width that holds the controls at full size: 8 to each edge, two steps
    # of 22, the play button of 52, and 12 on either side of it.
    _CONTROLS: ClassVar[float] = 136
    _SKIP: ClassVar[float] = 26  # the width of "+10s" at lux's default text size
    _SWITCHES: ClassVar[float] = 89  # the width of shuffle and repeat together
    _REPEAT: ClassVar[float] = 57  # from the left of shuffle to that of repeat
    _SPEED: ClassVar[float] = 14.5  # half of "1.25x" at lux's default text size
    _SIGN: ClassVar[float] = 5  # half of the sign on either side of the speed

    size: WindowSize

    @property
    def width(self) -> float:
        """Return the width of the bar, and of both drawings.

        The bar ends 4 pixels short of the column, as it does in the design.
        """
        return self.size.column - 4

    @property
    def times_end(self) -> float:
        """Return the right edge of the second time."""
        return self.width - 3

    @property
    def icons(self) -> float:
        """Return how large the controls are drawn, as a part of the design's size."""
        return min(1, self.width / self._CONTROLS)

    @property
    def previous(self) -> float:
        """Return the left edge of Previous."""
        return 8 * self.icons

    @property
    def play(self) -> float:
        """Return the left edge of the play button."""
        return self.width / 2 - 26 * self.icons

    @property
    def following(self) -> float:
        """Return the left edge of Next."""
        return self.width - 30 * self.icons

    @property
    def back(self) -> tuple[float, float]:
        """Return the middle of the skip back."""
        return self._skip(-1)

    @property
    def forward(self) -> tuple[float, float]:
        """Return the middle of the skip forward."""
        return self._skip(1)

    @property
    def shuffle(self) -> tuple[float, float]:
        """Return the left edge of shuffle, and the height of its middle."""
        if self._is_wide:
            return 0, self._LOWER
        return (self.width - self._SWITCHES) / 2, self._LOWER + self._LINE

    @property
    def repeat(self) -> tuple[float, float]:
        """Return the left edge of repeat, and the height of its middle."""
        left, middle = self.shuffle
        return left + self._REPEAT, middle

    @property
    def slower(self) -> tuple[float, float]:
        """Return the middle of the sign that lowers the speed."""
        across, middle = self.speed
        return across - self._to_sign, middle

    @property
    def speed(self) -> tuple[float, float]:
        """Return the middle of the speed."""
        if self._is_wide:
            return self.width - self._to_sign - self._SIGN - 1, self._LOWER
        return self.width / 2, self._LOWER + 2 * self._LINE

    @property
    def faster(self) -> tuple[float, float]:
        """Return the middle of the sign that raises the speed."""
        across, middle = self.speed
        return across + self._to_sign, middle

    @property
    def _to_sign(self) -> float:
        """Return how far each sign is from the middle of the speed."""
        return max(42, self._SPEED * self.size.text_scale + self._SIGN + 8)

    @property
    def _is_wide(self) -> bool:
        """Return whether a skip fits between play and the step on either side of it."""
        between = self.play - self.previous - 22 * self.icons
        return between >= self._SKIP * self.size.text_scale + 16

    def _skip(self, side: int) -> tuple[float, float]:
        """Return the middle of the skip to one ``side`` of play, -1 or 1."""
        play = self.width / 2
        if self._is_wide:
            # In the design play is 137 from the step, and 73 from the skip.
            step = play - self.previous - 11 * self.icons
            return play + side * step * 73 / 137, self.middle
        return play + side * play / 2, self._LOWER

    @property
    def drawing_width(self) -> int:
        """Return the width of both drawings."""
        return self.size.units(self.width)

    @property
    def bar_height(self) -> int:
        """Return the height of the bar's drawing."""
        return self.size.units(self._BAR_ROOM)

    @property
    def controls_height(self) -> int:
        """Return the height of the controls' drawing."""
        lines = 0 if self._is_wide else 2
        return self.size.units(self._CONTROLS_ROOM + lines * self._LINE)

    @property
    def bar_canvas(self) -> DesignCanvas:
        """Return what the bar is drawn on."""
        return DesignCanvas(self.size.text_scale)

    @property
    def controls_canvas(self) -> DesignCanvas:
        """Return what the controls are drawn on, under the bar's drawing."""
        return DesignCanvas(self.size.text_scale, self.bar_height + self._GAP)

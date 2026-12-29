"""``ControlsPlace`` -- where the approved design puts the bar and the controls.

They stand in the column beside the cover. All numbers are pixels on the screen, from
the top left corner of the area under the two lines of text. At the text size of the
design they are the design's. At any other the heights stay the same, and the bar and
the controls spread over the room that the margins of lux leave in the window. In a
window made narrower the three controls move together, so that Next stays in it, and
they shrink before they would touch.

The design also has controls that vox does not have yet: shuffle, repeat, back and
ahead ten seconds, and the two that change the speed. Their places stay empty here,
so that nothing moves on the day they arrive.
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
    _GAP: ClassVar[int] = 6  # what lux leaves between two elements, in its own units
    # The least width that holds the controls at full size: 8 to each edge, two steps
    # of 22, the play button of 52, and 12 on either side of it.
    _CONTROLS: ClassVar[float] = 136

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
    def speed(self) -> tuple[float, float]:
        """Return the middle of the speed."""
        return self.width - 48, 182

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
        return self.size.units(self._CONTROLS_ROOM)

    @property
    def bar_canvas(self) -> DesignCanvas:
        """Return what the bar is drawn on."""
        return DesignCanvas(self.size.text_scale)

    @property
    def controls_canvas(self) -> DesignCanvas:
        """Return what the controls are drawn on, under the bar's drawing."""
        return DesignCanvas(self.size.text_scale, self.bar_height + self._GAP)

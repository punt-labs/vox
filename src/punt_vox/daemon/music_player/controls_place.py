"""``ControlsPlace`` -- where the approved design puts the bar and the controls.

The design has two arrangements: across the whole window, which the idle window
shares, and in the column beside a cover. All numbers are pixels on the screen, from
the top left corner of the area under the two lines of text. At the text size of the
design they are the design's. At any other the heights stay the same, and the bar and
the controls spread over the room that the margins of lux leave in the window.

The design also has controls that vox does not have yet: shuffle, repeat, back and
ahead ten seconds, and the two that change the speed. Their places stay empty here,
so that nothing moves on the day they arrive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, Self, final

from punt_vox.daemon.music_player.design_canvas import DesignCanvas

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView

__all__ = ["WINDOW_WIDTH", "ControlsPlace"]

WINDOW_WIDTH: Final = 688  # what the window opens at, its frame included


@final
@dataclass(frozen=True, slots=True)
class ControlsPlace:
    """One arrangement of the bar, the two times, the controls and the speed.

    The bar and the controls are two drawings, because the bar changes every second
    and a click must not land on a control that is just being replaced.
    ``drawing_width``, ``bar_height`` and ``controls_height`` are the sizes of the two
    in lux units, which differ with the user's text size, ``text_scale``.
    """

    # What lux leaves between two elements, and from the edge of a window to what is in
    # it, in its own units.
    _GAP: ClassVar[int] = 6
    _MARGIN: ClassVar[int] = 13

    text_scale: float
    width: float  # of the bar, and of both drawings
    times_end: float  # the right edge of the second time
    bar: float  # the top of the bar
    previous: float  # the left edge of each control
    play: float
    following: float
    middle: float  # the line through the middle of the controls
    speed: tuple[float, float]  # the middle of the speed
    bar_room: float  # how high the drawing of the bar is
    controls_room: float  # the same of the controls

    @classmethod
    def of(cls, view: PlayerView, text_scale: float) -> Self:
        """Return the arrangement that ``view`` is shown in."""
        arrange = cls.wide if view.cover is None else cls.beside_cover
        return arrange(text_scale)

    @classmethod
    def wide(cls, text_scale: float) -> Self:
        """Return the arrangement across the window, with or without playback."""
        width = cls._room(text_scale)
        return cls(
            text_scale=text_scale,
            width=width,
            times_end=width,
            bar=16,
            previous=width / 2 - 148,
            play=width / 2 - 26,
            following=width / 2 + 126,
            middle=98,
            speed=(width - 48, 98),
            bar_room=52,
            controls_room=85,
        )

    @classmethod
    def beside_cover(cls, text_scale: float) -> Self:
        """Return the arrangement in the column beside a cover.

        Lux makes the two columns equal and leaves its gap between them. The bar ends
        4 pixels short of the column, as it does in the design.
        """
        gap = round(cls._GAP * text_scale)
        width = cls._room(text_scale) / 2 - gap - 4
        return cls(
            text_scale=text_scale,
            width=width,
            times_end=width - 3,
            bar=26,
            previous=8,
            play=width / 2 - 26,
            following=width - 30,
            middle=108,
            speed=(width - 48, 182),
            bar_room=62,
            controls_room=137,
        )

    @property
    def drawing_width(self) -> int:
        """Return the width of both drawings."""
        return self._units(self.width)

    @property
    def bar_height(self) -> int:
        """Return the height of the bar's drawing."""
        return self._units(self.bar_room)

    @property
    def controls_height(self) -> int:
        """Return the height of the controls' drawing."""
        return self._units(self.controls_room)

    @property
    def bar_canvas(self) -> DesignCanvas:
        """Return what the bar is drawn on."""
        return DesignCanvas(self.text_scale)

    @property
    def controls_canvas(self) -> DesignCanvas:
        """Return what the controls are drawn on, under the bar's drawing."""
        return DesignCanvas(self.text_scale, self.bar_height + self._GAP)

    @classmethod
    def _room(cls, text_scale: float) -> int:
        """Return the pixels between the margins, which grow with the text."""
        return WINDOW_WIDTH - 2 * round(cls._MARGIN * text_scale)

    def _units(self, pixels: float) -> int:
        """Return the whole lux units that hold ``pixels``; lux takes no others."""
        return math.ceil(pixels / self.text_scale)

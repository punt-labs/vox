"""``ControlsPlace`` -- where the approved design puts the bar and the controls.

The design has two arrangements: across the whole window, which the idle window
shares, and in the column beside a cover. All numbers are pixels on the screen, from
the top left corner of the area under the two lines of text. At the text size of the
design they are the design's. At any other the heights stay the same, and the bar and
the controls spread over the room that the margins of lux leave in the window. In a
window made narrower the three controls move together, so that Next stays in it, and
beside a cover they shrink before they would touch.

The design also has controls that vox does not have yet: shuffle, repeat, back and
ahead ten seconds, and the two that change the speed. Their places stay empty here,
so that nothing moves on the day they arrive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon.music_player.design_canvas import DesignCanvas

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.music_player.window_size import WindowSize

__all__ = ["ControlsPlace"]


@final
@dataclass(frozen=True, slots=True)
class ControlsPlace:
    """One arrangement of the bar, the two times, the controls and the speed.

    The bar and the controls are two drawings, because the bar changes every second
    and a click must not land on a control that is just being replaced.
    ``drawing_width``, ``bar_height`` and ``controls_height`` are the sizes of the two
    in lux units, which differ with the user's text size, ``text_scale``.
    """

    _GAP: ClassVar[int] = 6  # what lux leaves between two elements, in its own units
    _STEP_ROOM: ClassVar[int] = 30  # from the left edge of Next to the end of the row
    # The least width that holds the controls at full size beside a cover: 8 to each
    # edge, two steps of 22, the play button of 52, and 12 on either side of it.
    _CONTROLS: ClassVar[int] = 136
    _HALF_SPEED: ClassVar[int] = 16  # half the speed's width at lux's default text size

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
    icons: float = 1  # how large the controls are drawn, as a part of the design's size

    @classmethod
    def of(cls, view: PlayerView, size: WindowSize) -> Self:
        """Return the arrangement that ``view`` is shown in."""
        arrange = cls.wide if view.cover is None else cls.beside_cover
        return arrange(size)

    @classmethod
    def wide(cls, size: WindowSize) -> Self:
        """Return the arrangement across the window, with or without playback."""
        width = size.room
        return cls(
            text_scale=size.text_scale,
            width=width,
            times_end=width,
            bar=16,
            previous=max(0, width / 2 - 148),
            play=width / 2 - 26,
            following=min(width / 2 + 126, width - cls._STEP_ROOM),
            middle=98,
            speed=(width - 48, 98),
            bar_room=52,
            controls_room=85,
        )

    @classmethod
    def beside_cover(cls, size: WindowSize) -> Self:
        """Return the arrangement in the column beside a cover.

        The bar ends 4 pixels short of the column, as it does in the design. In a
        column too narrow for the three controls they shrink, and all between them.
        """
        width = size.column - 4
        icons = min(1, width / cls._CONTROLS)
        return cls(
            text_scale=size.text_scale,
            width=width,
            times_end=width - 3,
            bar=26,
            previous=8 * icons,
            play=width / 2 - 26 * icons,
            following=width - cls._STEP_ROOM * icons,
            middle=108,
            speed=(width - 48, 182),
            bar_room=62,
            controls_room=137,
            icons=icons,
        )

    @property
    def has_speed(self) -> bool:
        """Return whether the speed has a place clear of the controls."""
        across, line = self.speed
        left = across - self._HALF_SPEED * self.text_scale
        return line != self.middle or self.following + self._STEP_ROOM <= left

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

    def _units(self, pixels: float) -> int:
        """Return the whole lux units that hold ``pixels``; lux takes no others."""
        return math.ceil(pixels / self.text_scale)

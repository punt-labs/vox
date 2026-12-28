"""``ControlsPlace`` -- where the approved design puts the bar and the controls.

The design has two arrangements: across the whole window, which the idle window
shares, and in the column beside a cover. All numbers are the design's pixels, from
the top left corner of the area under the two lines of text.

The design also has controls that vox does not have yet: shuffle, repeat, back and
ahead ten seconds, and the two that change the speed. Their places stay empty here,
so that nothing moves on the day they arrive.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView

__all__ = ["ControlsPlace"]


@final
@dataclass(frozen=True, slots=True)
class ControlsPlace:
    """One arrangement of the bar, the two times, the controls and the speed.

    The bar and the controls are two drawings, because the bar changes every second
    and a click must not land on a control that is just being replaced.
    ``drawing_width``, ``bar_height`` and ``controls_height`` are the sizes of the two,
    in lux units.
    """

    # What lux leaves between two elements, in its own units.
    _GAP: ClassVar[int] = 6

    width: float
    times_end: float  # the right edge of the second time
    bar: float  # the top of the bar
    previous: float  # the left edge of each control
    play: float
    following: float
    middle: float  # the line through the middle of the controls
    speed: tuple[float, float]  # the middle of the speed
    drawing_width: int
    bar_height: int
    controls_height: int

    @classmethod
    def of(cls, view: PlayerView) -> Self:
        """Return the arrangement that ``view`` is shown in."""
        return cls.wide() if view.cover is None else cls.beside_cover()

    @classmethod
    def wide(cls) -> Self:
        """Return the arrangement across the window, with or without playback."""
        return cls(
            width=650,
            times_end=650,
            bar=16,
            previous=177,
            play=299,
            following=451,
            middle=98,
            speed=(602, 98),
            drawing_width=444,
            bar_height=36,
            controls_height=58,
        )

    @classmethod
    def beside_cover(cls) -> Self:
        """Return the arrangement in the column beside a cover."""
        return cls(
            width=312,
            times_end=309,
            bar=26,
            previous=8,
            play=130,
            following=282,
            middle=108,
            speed=(264, 182),
            drawing_width=214,
            bar_height=43,
            controls_height=94,
        )

    @property
    def controls_top(self) -> int:
        """Return how far the controls' drawing starts below the bar's, in units."""
        return self.bar_height + self._GAP

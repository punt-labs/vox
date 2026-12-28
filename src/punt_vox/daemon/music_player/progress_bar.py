"""``ProgressBar`` -- how much of the track has been played, and its two times."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final

from punt_vox.daemon.music_player.design_canvas import DesignCanvas

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.controls_place import ControlsPlace

__all__ = ["ProgressBar"]

_BAR_ID: Final = "music.progress"


@final
@dataclass(frozen=True, slots=True)
class ProgressBar:
    """Draw the bar with a time at each end of it. It has nothing to click."""

    _TRACK: ClassVar[str] = "#3A3A3A"
    _DIM: ClassVar[str] = "#4A4A4A"
    _THICKNESS: ClassVar[float] = 4
    _TIMES_BELOW: ClassVar[float] = 12  # from the top of the bar to the times
    _ZERO: ClassVar[str] = "0:00"

    place: ControlsPlace

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, of one size in every state."""
        canvas, place = DesignCanvas(), self.place
        end = place.times_end - canvas.width_of(self._ZERO)
        times = place.bar + self._TIMES_BELOW
        bottom = place.bar + self._THICKNESS
        return {
            "kind": "draw",
            "id": _BAR_ID,
            "width": place.drawing_width,
            "height": place.bar_height,
            "bg_color": "#00000000",
            "commands": [
                canvas.rect((0, place.bar), (place.width, bottom), self._TRACK),
                canvas.text((0, times), self._ZERO, self._DIM),
                canvas.text((end, times), self._ZERO, self._DIM),
            ],
        }

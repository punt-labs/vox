"""``ProgressBar`` -- how much of the track has been played, and its two times."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final

from punt_vox.daemon.music_player.design_canvas import DesignCanvas
from punt_vox.daemon.music_player.track_time import clock_time

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.music_player.controls_place import ControlsPlace
    from punt_vox.daemon.music_player.design_canvas import DrawCommand

__all__ = ["ProgressBar"]


@final
@dataclass(frozen=True, slots=True)
class ProgressBar:
    """Draw the bar with a time at each end of it. It has nothing to click.

    The drawing changes only when a whole second does, so rendering it more often
    sends nothing. Without a position the bar is empty between two dim zeros, and
    without a length only the time played is shown.
    """

    ELEMENT_ID: ClassVar[str] = "music.progress"
    _TRACK: ClassVar[str] = "#3A3A3A"
    _PLAYED: ClassVar[str] = "#FFFFFF"
    _TIME: ClassVar[str] = "#9A9A9A"
    _DIM: ClassVar[str] = "#4A4A4A"
    _THICKNESS: ClassVar[float] = 4
    _TIMES_BELOW: ClassVar[float] = 12  # from the top of the bar to the times
    _CANVAS: ClassVar[DesignCanvas] = DesignCanvas()

    place: ControlsPlace
    position: PlaybackPosition | None = None  # None when it is not known
    now: float = 0  # the moment to show, on the clock the position was read by

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, of one size in every state."""
        return {
            "kind": "draw",
            "id": self.ELEMENT_ID,
            "width": self.place.drawing_width,
            "height": self.place.bar_height,
            "bg_color": "#00000000",
            "commands": [self._line(self.place.width, self._TRACK), *self._progress()],
        }

    def _progress(self) -> list[DrawCommand]:
        """Return the played part of the bar and the times that are known."""
        position = self.position
        if position is None:
            return self._times(self._DIM, 0, 0)
        played, length = position.at(self.now) // 1000, position.duration_ms
        if length is None:
            return self._times(self._TIME, played)
        times = self._times(self._TIME, played, round(length / 1000))
        if not played:
            return times
        # The last second is rarely a whole one, and the bar is full at the end of it.
        at_end = position.at(self.now) >= length
        share = 1 if at_end else played * 1000 / length
        return [self._line(self.place.width * share, self._PLAYED), *times]

    def _line(self, width: float, color: str) -> DrawCommand:
        """Return the bar as far as ``width``."""
        top = self.place.bar
        return self._CANVAS.rect((0, top), (width, top + self._THICKNESS), color)

    def _times(self, color: str, played: int, *length: int) -> list[DrawCommand]:
        """Return the time played at the left and any length at the right."""
        top = self.place.bar + self._TIMES_BELOW
        drawn = [self._CANVAS.text((0, top), clock_time(played), color)]
        for words in map(clock_time, length):
            left = self.place.times_end - self._CANVAS.width_of(words)
            drawn.append(self._CANVAS.text((left, top), words, color))
        return drawn

"""``TransportRow`` -- previous, play or pause, next, and the speed, in one picture.

A lux button takes the theme's colours, so the bold play button cannot be made of
one. One drawing with three click regions can. It has the same size in every state,
so nothing moves when playback starts or stops, and it fills the width it stands in,
so the controls stand exactly where :class:`ControlsPlace` puts them.

What each control shows, and whether it can be clicked, is a pure function of the
:class:`PlayerView`:

* the play button shows pause while playing and play while paused;
* previous works whenever something plays, the first track included, where it
  starts the track again;
* next does nothing on the last track, but works while a track that left its album
  plays, as it then starts the album's first one;
* with nothing playing no control works, and an album row starts playback. With mpv
  gone for good none works either. While mpv is only being started again they all do,
  and it does what they say once it is back.

The speed is always the normal one, and only shown: vox cannot change it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final

from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.player_view import PlayerMode, PlayerView
from punt_vox.daemon.music_player.wire import MusicTopic, TransportControl

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.design_canvas import DesignCanvas, DrawCommand
    from punt_vox.daemon.music_player.window_look import Palette, WindowLook

__all__ = ["SwitchIcons", "TransportIcons", "TransportRow"]

type _Point = tuple[float, float]

_ROW_ID: Final = "music.transport"
_BACKGROUND: Final = "#00000000"


@final
@dataclass(frozen=True, slots=True)
class TransportIcons:
    """Draw the transport shapes around one horizontal line, ``middle``.

    The play button is a filled square and the only bold shape. A control that
    does nothing keeps its shape and loses its contrast. Every length is in the
    design's pixels, and drawn ``scale`` times as long.
    """

    _BUTTON: ClassVar[float] = 52
    _STEP: ClassVar[float] = 22

    canvas: DesignCanvas
    palette: Palette
    middle: float
    scale: float = 1

    @property
    def button(self) -> float:
        """Return the side of the play button."""
        return self._BUTTON * self.scale

    @property
    def step(self) -> float:
        """Return the width of previous and of next."""
        return self._STEP * self.scale

    def previous(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return a bar and a triangle pointing back at it."""
        color = self.palette.ink if enabled else self.palette.off
        return [
            self._bar(left, (0, 4), 10, color),
            self._arrow(left, (self._STEP, 6), 10, color),
        ]

    def next(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return a triangle and the bar it points at."""
        color = self.palette.ink if enabled else self.palette.off
        return [
            self._arrow(left, (0, 16), 10, color),
            self._bar(left, (18, self._STEP), 10, color),
        ]

    def pause(self, left: float) -> list[DrawCommand]:
        """Return the square with two bars: a click pauses."""
        return [
            self._button(left, self.palette.ink),
            self._bar(left, (16, 23), 12, self.palette.sign),
            self._bar(left, (29, 36), 12, self.palette.sign),
        ]

    def play(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return the square with a triangle: a click resumes, or nothing plays."""
        square, arrow = (
            (self.palette.ink, self.palette.sign)
            if enabled
            else (self.palette.off_square, self.palette.off_sign)
        )
        return [
            self._button(left, square),
            self._arrow(left, (17, 38), 12, arrow),
        ]

    def _button(self, left: float, color: str) -> DrawCommand:
        return self._bar(left, (0, self._BUTTON), self._BUTTON / 2, color)

    def _bar(
        self, left: float, sides: tuple[float, float], half: float, color: str
    ) -> DrawCommand:
        """Return a rectangle between two ``sides``, ``half`` of it above ``middle``."""
        start, end = (left + side * self.scale for side in sides)
        above = half * self.scale
        return self.canvas.rect(
            (start, self.middle - above), (end, self.middle + above), color
        )

    def _arrow(
        self, left: float, ends: tuple[float, float], half: float, color: str
    ) -> DrawCommand:
        """Return a triangle from its base to its tip, ``half`` of it above."""
        base, tip = (left + end * self.scale for end in ends)
        return self.canvas.triangle(base, tip, self.middle, half * self.scale, color)


@final
@dataclass(frozen=True, slots=True)
class SwitchIcons:
    """Draw shuffle, repeat and the signs beside the speed, in the design's pixels.

    They are lines rather than filled shapes, so that they step back behind the
    transport. A switch is in the full text colour exactly while it is on.
    """

    _ARROW: ClassVar[tuple[float, float]] = (9, 6)  # its length and half its height
    _APART: ClassVar[float] = 7  # each of the two lines of a switch from its middle
    _STROKE: ClassVar[float] = 2
    _SIGN: ClassVar[float] = 5  # half of a minus or a plus
    _HAIRLINE: ClassVar[float] = 1

    canvas: DesignCanvas
    palette: Palette

    def shuffle(self, at: _Point, *, on: bool) -> list[DrawCommand]:
        """Return two lines that cross, with an arrow at the end of each."""
        left, middle = at
        color = self._switch(on=on)
        drawn: list[DrawCommand] = []
        for start, end in ((-self._APART, self._APART), (self._APART, -self._APART)):
            path = [(0, start), (8.5, start), (19.5, end), (27, end)]
            points = [(left + x, middle + y) for x, y in path]
            drawn += self._arrow_line(points, 1, color)
        return drawn

    def repeat(self, at: _Point, *, on: bool) -> list[DrawCommand]:
        """Return two arrows that chase each other around a rectangle."""
        left, middle = at
        color = self._switch(on=on)
        ahead = [(1, 0), (1, -self._APART), (23, -self._APART)]
        back = [(31, 0), (31, self._APART), (9, self._APART)]
        return [
            *self._arrow_line([(left + x, middle + y) for x, y in ahead], 1, color),
            *self._arrow_line([(left + x, middle + y) for x, y in back], -1, color),
        ]

    def minus(self, at: _Point, *, enabled: bool) -> list[DrawCommand]:
        """Return the sign that lowers the speed, around ``at``."""
        x, y = at
        ends = [(x - self._SIGN, y), (x + self._SIGN, y)]
        return [self.canvas.line(ends, self._HAIRLINE, self._sign(enabled=enabled))]

    def plus(self, at: _Point, *, enabled: bool) -> list[DrawCommand]:
        """Return the sign that raises the speed, around ``at``."""
        x, y = at
        ends = [(x, y - self._SIGN), (x, y + self._SIGN)]
        upright = self.canvas.line(ends, self._HAIRLINE, self._sign(enabled=enabled))
        return [*self.minus(at, enabled=enabled), upright]

    def _arrow_line(
        self, points: list[_Point], ahead: int, color: str
    ) -> list[DrawCommand]:
        """Return a line with an arrow at its end, pointing right or, for -1, left."""
        base, middle = points[-1]
        length, half = self._ARROW
        tip = base + ahead * length
        return [
            self.canvas.line(points, self._STROKE, color),
            self.canvas.triangle(base, tip, middle, half, color),
        ]

    def _switch(self, *, on: bool) -> str:
        return self.palette.ink if on else self.palette.quiet

    def _sign(self, *, enabled: bool) -> str:
        return self.palette.quiet if enabled else self.palette.faint


@final
@dataclass(frozen=True, slots=True)
class TransportRow:
    """Project the player view onto the drawn transport controls and the speed."""

    _SPEED: ClassVar[str] = "1.0x"

    view: PlayerView
    look: WindowLook

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, with a click region for each control that works."""
        place, icons = self._place, self._icons
        return {
            "kind": "draw",
            "id": _ROW_ID,
            "width": place.drawing_width,
            "height": place.controls_height,
            "bg_color": _BACKGROUND,
            "commands": [
                *icons.previous(place.previous, enabled=self._active),
                *self._play_button(),
                *icons.next(place.following, enabled=self._has_next),
                *self._speed(),
            ],
            "regions": self._regions(),
            "handlers": [
                {
                    "event": "click",
                    "factory": "noop",
                    "wrap": [
                        {
                            "decorator": "publish",
                            "topics": [MusicTopic.CONTROL.value],
                        }
                    ],
                }
            ],
        }

    @property
    def _place(self) -> ControlsPlace:
        return ControlsPlace(self.look.size)

    @property
    def _icons(self) -> TransportIcons:
        place = self._place
        return TransportIcons(
            place.controls_canvas, self.look.palette, place.middle, place.icons
        )

    def _play_button(self) -> list[DrawCommand]:
        """Return the bold button showing what a click on it does."""
        if self.view.mode is PlayerMode.PLAYING:
            return self._icons.pause(self._place.play)
        return self._icons.play(self._place.play, enabled=self._active)

    def _speed(self) -> list[DrawCommand]:
        """Return the speed, between the places of the controls that will change it."""
        place = self._place
        canvas = place.controls_canvas
        return [canvas.text_around(place.speed, self._SPEED, self.look.palette.detail)]

    def _regions(self) -> list[dict[str, object]]:
        """Return one region per working control, named by what a click does."""
        if not self._active:
            return []
        place, half_step = self._place, self._icons.step / 2
        playing = self.view.mode is PlayerMode.PLAYING
        toggle = TransportControl.PAUSE if playing else TransportControl.RESUME
        previous = place.previous + half_step
        play = place.play + self._icons.button / 2
        following = place.following + half_step
        before, after = (previous + play) / 2, (play + following) / 2
        regions = [
            self._region(TransportControl.PREV, previous, (0, before)),
            self._region(toggle, play, (before, after)),
        ]
        if self._has_next:
            regions.append(
                self._region(TransportControl.NEXT, following, (after, place.width))
            )
        return regions

    def _region(
        self, control: TransportControl, across: float, free: tuple[float, float]
    ) -> dict[str, object]:
        """Return a click area as big as the play button, or as ``free`` allows."""
        half, middle = self._icons.button / 2, self._place.middle
        left, right = free
        low = (max(left, across - half), middle - half)
        high = (min(right, across + half), middle + half)
        point = self._icons.canvas.point
        return {"id": control.value, "min": point(low), "max": point(high)}

    @property
    def _active(self) -> bool:
        """Return whether the controls work: something plays or is paused."""
        return self.view.mode.takes_controls

    @property
    def _has_next(self) -> bool:
        """Return whether next moves on: from outside the album, to its first track."""
        cursor = self.view.now_playing
        follows = cursor is not None and cursor.index < cursor.of
        return self._active and (self.view.unlisted or follows)

"""``TransportRow`` -- the controls and the settings of playback, in one picture.

A lux button takes the theme's colours, so the bold play button cannot be made of
one. One drawing with a click region for each control can. It has the same size in
every state, so nothing moves when playback starts or stops, and it fills the width it
stands in, so the controls stand exactly where :class:`ControlsPlace` puts them.

What each control shows, and whether it can be clicked, is a pure function of the
:class:`PlayerView`:

* the play button shows pause while playing and play while paused;
* previous and the two skips work whenever something plays, the first track included,
  where previous starts the track again;
* next works until the last track of the album;
* with nothing playing none of these work, and an album row starts playback. With mpv
  gone for good none does either. While mpv is only being started again they all do,
  and it does what they say once it is back;
* shuffle, repeat and the speed work in every state. A click on the speed itself makes
  it the normal one, and the sign for a speed that there is not does nothing.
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
_NORMAL: Final = 1.0  # the speed of a recording as it was made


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

    @staticmethod
    def shuffle_middle(at: _Point) -> _Point:
        """Return the middle of a shuffle whose left edge is ``at``."""
        return at[0] + 18, at[1]

    @staticmethod
    def repeat_middle(at: _Point) -> _Point:
        """Return the middle of a repeat whose left edge is ``at``."""
        return at[0] + 16, at[1]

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
class _Spot:
    """The middle of a control, and what a click on it does."""

    control: TransportControl
    at: _Point
    works: bool = True


@final
@dataclass(frozen=True, slots=True)
class TransportRow:
    """Project the player view onto the drawn controls and settings."""

    _SKIPS: ClassVar[tuple[str, str]] = ("-10s", "+10s")

    view: PlayerView
    look: WindowLook

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, with a click region for each control that works."""
        place = self._place
        return {
            "kind": "draw",
            "id": _ROW_ID,
            "width": place.drawing_width,
            "height": place.controls_height,
            "bg_color": _BACKGROUND,
            "commands": [*self._transport(), *self._settings()],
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

    def _transport(self) -> list[DrawCommand]:
        """Return previous, play, next and the two skips."""
        place, icons = self._place, self._icons
        color = self.look.palette.ink if self._active else self.look.palette.off
        skips = zip((place.back, place.forward), self._SKIPS, strict=True)
        return [
            *icons.previous(place.previous, enabled=self._active),
            *self._play_button(),
            *icons.next(place.following, enabled=self._has_next),
            *(place.controls_canvas.text_around(at, by, color) for at, by in skips),
        ]

    def _play_button(self) -> list[DrawCommand]:
        """Return the bold button showing what a click on it does."""
        if self.view.mode is PlayerMode.PLAYING:
            return self._icons.pause(self._place.play)
        return self._icons.play(self._place.play, enabled=self._active)

    def _settings(self) -> list[DrawCommand]:
        """Return shuffle, repeat, and the speed between its two signs."""
        place, settings, palette = self._place, self.view.settings, self.look.palette
        canvas = place.controls_canvas
        icons = SwitchIcons(canvas, palette)
        color = palette.detail if settings.speed == _NORMAL else palette.ink
        return [
            *icons.shuffle(place.shuffle, on=settings.shuffle),
            *icons.repeat(place.repeat, on=settings.repeat),
            *icons.minus(place.slower, enabled=self._can_slow),
            canvas.text_around(place.speed, self._speed, color),
            *icons.plus(place.faster, enabled=self._can_hurry),
        ]

    @property
    def _speed(self) -> str:
        """Return the speed with one decimal, or with two when it has them."""
        return f"{self.view.settings.speed:.2f}".removesuffix("0") + "x"

    def _regions(self) -> list[dict[str, object]]:
        """Return one region per working control, named by what a click does.

        Each is as big as the play button, or ends halfway to its neighbour. One that
        does not work keeps its room, so a click on it does nothing.
        """
        spots = self._spots()
        return [self._region(s, self._room(s, spots)) for s in spots if s.works]

    def _room(self, spot: _Spot, spots: list[_Spot]) -> tuple[float, float]:
        """Return the ends of the room around ``spot``, halfway to its neighbours.

        The first and the last control of a line have it up to the drawing's edge.
        """
        across, line = spot.at
        middles = [x for x, y in (s.at for s in spots) if y == line]
        beyond = [-middles[0], *middles, 2 * self._place.width - middles[-1]]
        index = middles.index(across)
        return (beyond[index] + across) / 2, (across + beyond[index + 2]) / 2

    def _spots(self) -> list[_Spot]:
        """Return every control, working or not, each line from left to right."""
        place, half_step = self._place, self._icons.step / 2
        active, middle = self._active, place.middle
        settings = self.view.settings
        playing = self.view.mode is PlayerMode.PLAYING
        toggle = TransportControl.PAUSE if playing else TransportControl.RESUME
        shuffle = (
            TransportControl.SHUFFLE_OFF
            if settings.shuffle
            else TransportControl.SHUFFLE_ON
        )
        repeat = (
            TransportControl.REPEAT_OFF
            if settings.repeat
            else TransportControl.REPEAT_ON
        )
        after = place.following + half_step
        play = place.play + self._icons.button / 2
        return [
            _Spot(TransportControl.PREV, (place.previous + half_step, middle), active),
            _Spot(TransportControl.BACK, place.back, active),
            _Spot(toggle, (play, middle), active),
            _Spot(TransportControl.FORWARD, place.forward, active),
            _Spot(TransportControl.NEXT, (after, middle), self._has_next),
            _Spot(shuffle, SwitchIcons.shuffle_middle(place.shuffle)),
            _Spot(repeat, SwitchIcons.repeat_middle(place.repeat)),
            _Spot(TransportControl.SLOWER, place.slower, self._can_slow),
            _Spot(TransportControl.NORMAL_SPEED, place.speed),
            _Spot(TransportControl.FASTER, place.faster, self._can_hurry),
        ]

    def _region(self, spot: _Spot, free: tuple[float, float]) -> dict[str, object]:
        """Return a click area as big as the play button, or as ``free`` allows.

        It ends with the drawing, which at small text ends just under the last line.
        """
        half, (across, middle) = self._icons.button / 2, spot.at
        left, right = free
        point = self._icons.canvas.point
        end, low = point((min(right, across + half), middle + half))
        return {
            "id": spot.control.value,
            "min": point((max(left, across - half), middle - half)),
            "max": [end, min(low, self._place.controls_height)],
        }

    @property
    def _active(self) -> bool:
        """Return whether the transport works: something plays or is paused."""
        return self.view.mode.takes_controls

    @property
    def _has_next(self) -> bool:
        now, unlisted = self.view.now_playing, self.view.unlisted
        return self._active and (unlisted or (now is not None and now.index < now.of))

    @property
    def _can_slow(self) -> bool:
        return self.view.settings.slower != self.view.settings.speed

    @property
    def _can_hurry(self) -> bool:
        return self.view.settings.faster != self.view.settings.speed

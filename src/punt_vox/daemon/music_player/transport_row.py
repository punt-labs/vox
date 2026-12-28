"""``TransportRow`` -- previous, play or pause, and next, drawn as one picture.

A lux button takes the theme's colours and a row of them shares the width equally,
so neither the white play button nor the centred controls can be made of buttons.
One drawing with three click regions can. It has the same size in every state, and
the room above the controls is kept for a progress bar, so nothing moves when
playback starts or stops.

What each control shows, and whether it can be clicked, is a pure function of the
:class:`PlayerView`:

* the play button shows pause while playing and play while paused;
* previous works whenever something plays, the first track included, where it
  starts the track again;
* next does nothing on the last track;
* with nothing playing no control works. An album row starts playback.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Final, Self, final

from punt_vox.daemon.music_player.player_view import PlayerMode, PlayerView
from punt_vox.daemon.music_player.wire import MusicTopic, TransportControl

__all__ = ["ControlPlaces", "TransportIcons", "TransportRow"]

_ROW_ID: Final = "music.transport"
_BACKGROUND: Final = "#00000000"


type _Point = tuple[float, float]
# One lux draw command; its fields differ by command, so it stays a wire dict.
type DrawCommand = dict[str, object]


@final
@dataclass(frozen=True, slots=True)
class TransportIcons:
    """Draw the transport shapes around one horizontal centre line, ``middle``.

    The play button is a filled square and the only bold shape. A control that
    does nothing keeps its shape and loses its contrast.
    """

    BUTTON: ClassVar[int] = 52
    STEP: ClassVar[int] = 23
    _BRIGHT: ClassVar[str] = "#FFFFFF"
    _DARK: ClassVar[str] = "#202020"
    _DIM: ClassVar[str] = "#4A4A4A"
    _BUTTON_OFF: ClassVar[str] = "#3A3A3A"
    _PLAY_OFF: ClassVar[str] = "#7A7A7A"

    middle: int

    def previous(self, left: int, *, enabled: bool) -> list[DrawCommand]:
        """Return a bar and a triangle pointing back at it."""
        color = self._BRIGHT if enabled else self._DIM
        right = left + self.STEP
        return [
            self._bar((left, self.middle - 10), (left + 4, self.middle + 10), color),
            self._triangle(right, left + 6, 10, color),
        ]

    def next(self, left: int, *, enabled: bool) -> list[DrawCommand]:
        """Return a triangle and the bar it points at."""
        color = self._BRIGHT if enabled else self._DIM
        right = left + self.STEP
        return [
            self._triangle(left, right - 6, 10, color),
            self._bar((right - 4, self.middle - 10), (right, self.middle + 10), color),
        ]

    def pause(self, left: int) -> list[DrawCommand]:
        """Return the square with two bars: a click pauses."""
        top, bottom = self.middle - 13, self.middle + 12
        return [
            self._button(left, self._BRIGHT),
            self._bar((left + 16, top), (left + 23, bottom), self._DARK),
            self._bar((left + 29, top), (left + 36, bottom), self._DARK),
        ]

    def play(self, left: int, *, enabled: bool) -> list[DrawCommand]:
        """Return the square with a triangle: a click resumes, or nothing plays."""
        square, arrow = (
            (self._BRIGHT, self._DARK)
            if enabled
            else (self._BUTTON_OFF, self._PLAY_OFF)
        )
        return [
            self._button(left, square),
            self._triangle(left + 17, left + 39, 13, arrow),
        ]

    def _button(self, left: int, color: str) -> DrawCommand:
        half = self.BUTTON // 2
        return self._bar(
            (left, self.middle - half), (left + self.BUTTON, self.middle + half), color
        )

    def _triangle(self, base: int, tip: int, half: int, color: str) -> DrawCommand:
        """Return a triangle from its upright side at ``base`` to its ``tip``."""
        return {
            "cmd": "triangle",
            "p1": [base, self.middle - half],
            "p2": [base, self.middle + half],
            "p3": [tip, self.middle],
            "color": color,
            "filled": True,
        }

    @staticmethod
    def _bar(low: _Point, high: _Point, color: str) -> DrawCommand:
        return {
            "cmd": "rect",
            "min": list(low),
            "max": list(high),
            "color": color,
            "filled": True,
        }


@final
@dataclass(frozen=True, slots=True)
class ControlPlaces:
    """The size of the drawing and where the left edge of each control is in it.

    Without a cover the drawing has the window's width and the same places in every
    state, so starting and stopping move nothing.
    """

    width: int = 648
    height: int = 128
    middle: int = 100
    previous: int = 176
    play: int = 298
    next: int = 449

    @classmethod
    def beside_cover(cls) -> Self:
        """Return the places in the narrower room to the right of a cover."""
        return cls(width=320, height=150, middle=120, previous=8, play=130, next=281)


@final
@dataclass(frozen=True, slots=True)
class TransportRow:
    """Project the player view onto the drawn transport controls."""

    # Room around a step icon that still counts as a click on it.
    _MARGIN: ClassVar[int] = 14

    view: PlayerView
    places: ControlPlaces = field(default_factory=ControlPlaces)

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, with a click region for each control that works."""
        return {
            "kind": "draw",
            "id": _ROW_ID,
            "width": self.places.width,
            "height": self.places.height,
            "bg_color": _BACKGROUND,
            "commands": [
                *self._icons.previous(self.places.previous, enabled=self._active),
                *self._play_button(),
                *self._icons.next(self.places.next, enabled=self._has_next),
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

    def _play_button(self) -> list[dict[str, object]]:
        """Return the bold button showing what a click on it does."""
        if self.view.mode is PlayerMode.PLAYING:
            return self._icons.pause(self.places.play)
        return self._icons.play(self.places.play, enabled=self._active)

    def _regions(self) -> list[dict[str, object]]:
        """Return one region per working control, named by what a click does."""
        if not self._active:
            return []
        playing = self.view.mode is PlayerMode.PLAYING
        toggle = TransportControl.PAUSE if playing else TransportControl.RESUME
        regions = [
            self._region(TransportControl.PREV, self.places.previous - self._MARGIN),
            self._region(toggle, self.places.play),
        ]
        if self._has_next:
            regions.append(
                self._region(TransportControl.NEXT, self.places.next - self._MARGIN)
            )
        return regions

    def _region(self, control: TransportControl, left: int) -> dict[str, object]:
        """Return the click area ``left`` starts, kept inside the drawing."""
        half = TransportIcons.BUTTON // 2
        middle = self.places.middle
        return {
            "id": control.value,
            "min": [max(0, left), middle - half],
            "max": [left + TransportIcons.BUTTON, middle + half],
        }

    @property
    def _icons(self) -> TransportIcons:
        """Return the shapes, drawn at the height this drawing puts them."""
        return TransportIcons(self.places.middle)

    @property
    def _active(self) -> bool:
        """Return whether something plays; paused counts."""
        return self.view.mode.is_active

    @property
    def _has_next(self) -> bool:
        """Return whether a track follows the current one."""
        cursor = self.view.now_playing
        return cursor is not None and cursor.index < cursor.of

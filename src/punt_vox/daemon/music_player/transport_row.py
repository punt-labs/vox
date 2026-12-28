"""``TransportRow`` -- previous, play or pause, and next, drawn as one picture.

A lux button takes the theme's colours, so the white play button cannot be made of
one. One drawing with three click regions can. It has the same size in every state,
so nothing moves when playback starts or stops.

Lux draws a drawing at the user's text size: every length here is multiplied by the
text size the user chose over lux's default one. So the controls keep their
proportion to the words around them, and nothing here may scale them again.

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
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final, final

from punt_vox.daemon.music_player.player_view import PlayerMode, PlayerView
from punt_vox.daemon.music_player.wire import MusicTopic, TransportControl

__all__ = ["TransportIcons", "TransportRow"]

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

    BUTTON: ClassVar[float] = 35.3
    STEP: ClassVar[float] = 15.1
    _BRIGHT: ClassVar[str] = "#FFFFFF"
    _DARK: ClassVar[str] = "#202020"
    _DIM: ClassVar[str] = "#4A4A4A"
    _BUTTON_OFF: ClassVar[str] = "#3A3A3A"
    _PLAY_OFF: ClassVar[str] = "#7A7A7A"

    middle: float

    def previous(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return a bar and a triangle pointing back at it."""
        color = self._BRIGHT if enabled else self._DIM
        right = left + self.STEP
        return [
            self._bar((left, self.middle - 7), (left + 2.75, self.middle + 7), color),
            self._triangle(right, left + 4, 7, color),
        ]

    def next(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return a triangle and the bar it points at."""
        color = self._BRIGHT if enabled else self._DIM
        right = left + self.STEP
        return [
            self._triangle(left, right - 4, 7, color),
            self._bar((right - 2.75, self.middle - 7), (right, self.middle + 7), color),
        ]

    def pause(self, left: float) -> list[DrawCommand]:
        """Return the square with two bars: a click pauses."""
        top, bottom = self.middle - 8.5, self.middle + 8.5
        return [
            self._button(left, self._BRIGHT),
            self._bar((left + 11, top), (left + 15.75, bottom), self._DARK),
            self._bar((left + 19.75, top), (left + 24.5, bottom), self._DARK),
        ]

    def play(self, left: float, *, enabled: bool) -> list[DrawCommand]:
        """Return the square with a triangle: a click resumes, or nothing plays."""
        square, arrow = (
            (self._BRIGHT, self._DARK)
            if enabled
            else (self._BUTTON_OFF, self._PLAY_OFF)
        )
        return [
            self._button(left, square),
            self._triangle(left + 11.5, left + 26.5, 9, arrow),
        ]

    def _button(self, left: float, color: str) -> DrawCommand:
        half = self.BUTTON / 2
        return self._bar(
            (left, self.middle - half), (left + self.BUTTON, self.middle + half), color
        )

    def _triangle(
        self, base: float, tip: float, half: float, color: str
    ) -> DrawCommand:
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
class TransportRow:
    """Project the player view onto the drawn transport controls.

    The step controls stand at an equal, small distance from the play button, which
    is in the middle of the drawing.
    """

    WIDTH: ClassVar[int] = 130
    HEIGHT: ClassVar[int] = 49
    _ICONS: ClassVar[TransportIcons] = TransportIcons(middle=23.5)
    _PREV: ClassVar[float] = 6.4
    _PLAY: ClassVar[float] = 47.5
    _NEXT: ClassVar[float] = 108.9
    # Room around a step icon that still counts as a click on it.
    _MARGIN: ClassVar[float] = 10

    view: PlayerView

    def to_dict(self) -> dict[str, object]:
        """Return the drawing, with a click region for each control that works."""
        return {
            "kind": "draw",
            "id": _ROW_ID,
            "width": self.WIDTH,
            "height": self.HEIGHT,
            "bg_color": _BACKGROUND,
            "commands": [
                *self._ICONS.previous(self._PREV, enabled=self._active),
                *self._play_button(),
                *self._ICONS.next(self._NEXT, enabled=self._has_next),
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
            return self._ICONS.pause(self._PLAY)
        return self._ICONS.play(self._PLAY, enabled=self._active)

    def _regions(self) -> list[dict[str, object]]:
        """Return one region per working control, named by what a click does."""
        if not self._active:
            return []
        playing = self.view.mode is PlayerMode.PLAYING
        toggle = TransportControl.PAUSE if playing else TransportControl.RESUME
        regions = [
            self._region(TransportControl.PREV, self._PREV - self._MARGIN),
            self._region(toggle, self._PLAY),
        ]
        if self._has_next:
            regions.append(
                self._region(TransportControl.NEXT, self._NEXT - self._MARGIN)
            )
        return regions

    def _region(self, control: TransportControl, left: float) -> dict[str, object]:
        """Return the click area ``left`` starts, kept inside the drawing."""
        half = TransportIcons.BUTTON / 2
        middle = self._ICONS.middle
        return {
            "id": control.value,
            "min": [max(0, left), middle - half],
            "max": [min(self.WIDTH, left + TransportIcons.BUTTON), middle + half],
        }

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

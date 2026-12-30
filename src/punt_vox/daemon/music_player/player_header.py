"""``PlayerHeader`` -- the window above the tabs: what plays and its controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.design_canvas import DesignCanvas
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.transport_row import TransportRow

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.music_player.design_canvas import DrawCommand
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.music_player.window_look import WindowLook
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["CoverSquare", "PlayerHeader"]


@final
@dataclass(frozen=True, slots=True)
class CoverSquare:
    """The cover of what plays, or a drawn note of the same size in its place.

    A window that is too narrow for it at full size has a smaller one, as wide as its
    column. Lux takes the size of an image in pixels and that of a drawing in units
    of its own. So the square is a whole number of units: then a cover and a note are
    equally large, and nothing under them moves when one follows the other.
    """

    _SIDE: ClassVar[int] = 300
    _BORDER: ClassVar[int] = 1

    # The note, in a square with a side of 200, which its shapes are centred in.
    _DESIGN: ClassVar[int] = 200
    _MOVED: ClassVar[tuple[float, float]] = (-2, -3.8)
    _HEAD: ClassVar[float] = 13.6
    _HEADS: ClassVar[tuple[tuple[float, float], ...]] = ((76, 132), (128, 132))
    # The left, top, right and bottom of the two stems and of the beam.
    _BARS: ClassVar[tuple[tuple[float, float, float, float], ...]] = (
        (84, 62, 89.6, 132),
        (136, 62, 141.6, 132),
        (84, 62, 141.6, 76),
    )

    # None: nothing plays, or what plays has no cover.
    cover: Path | None
    look: WindowLook

    def to_dict(self) -> dict[str, object]:
        """Return the cover as an image, or the note as a drawing."""
        if self.cover is None:
            return {
                "kind": "draw",
                "id": "music.note",
                "width": self._units,
                "height": self._units,
                "bg_color": "#00000000",
                "commands": self._note(),
            }
        side = round(self._pixels)
        return {
            "kind": "image",
            "id": "music.cover",
            "path": str(self.cover),
            "width": side,
            "height": side,
        }

    @property
    def _units(self) -> int:
        """Return the side in lux units: as many as there is room for."""
        size = self.look.size
        # A text size of 12.5 has room for exactly 252, whatever the last digit says.
        return int(min(self._SIDE, size.column) / size.text_scale + 0.01)

    @property
    def _pixels(self) -> float:
        return self._units * self.look.size.text_scale

    def _note(self) -> list[DrawCommand]:
        """Return a quiet square with a thin border and two joined notes in it."""
        palette, side, border = self.look.palette, self._pixels, self._BORDER
        canvas = DesignCanvas(self.look.size.text_scale)
        inner = side - border
        return [
            canvas.rect((0, 0), (side, side), palette.cover_border),
            canvas.rect((border, border), (inner, inner), palette.cover_square),
            *(
                canvas.circle(
                    self._at(*head), self._HEAD * self._enlarged, palette.cover_note
                )
                for head in self._HEADS
            ),
            *(
                canvas.rect(
                    self._at(left, top), self._at(right, bottom), palette.cover_note
                )
                for left, top, right, bottom in self._BARS
            ),
        ]

    @property
    def _enlarged(self) -> float:
        """Return how many pixels one length of the note's design takes."""
        return self._pixels / self._DESIGN

    def _at(self, x: float, y: float) -> tuple[float, float]:
        """Return a point of the note's design in the square."""
        right, down = self._MOVED
        return (x + right) * self._enlarged, (y + down) * self._enlarged


@final
@dataclass(frozen=True, slots=True)
class PlayerHeader:
    """Stack the two lines, the bar and the controls, beside the cover."""

    view: PlayerView
    albums: tuple[Album, ...]
    track: TrackDetails | None  # None when no single track is known
    now: float  # the moment shown, on the clock the position was read by
    look: WindowLook

    def elements(self) -> list[dict[str, object]]:
        """Return the header, the same elements at the same places in every state."""
        look = self.look
        bar = ProgressBar(
            ControlsPlace(look.size), self._position(), self.now, look.palette
        )
        lines = [
            *NowPlayingBlock(self.view, self.albums, self.track, look.size).elements(),
            bar.to_dict(),
            TransportRow(self.view, look).to_dict(),
        ]
        cover = CoverSquare(self.view.cover, look).to_dict()
        beside = self._group("music.beside", "rows", lines)
        return [self._group("music.header", "columns", [cover, beside])]

    def _position(self) -> PlaybackPosition | None:
        """Return how far the track is, or its start until that has been read.

        The player has no file for a moment between two tracks. An empty bar with no
        length there would blink at every track change. It stays empty while no track
        can be heard, as then nobody knows how far the track is.
        """
        view, track = self.view, self.track
        if view.position is not None or track is None or not view.can_skip:
            return view.position
        return PlaybackPosition(
            0, track.duration_ms, advancing=False, measured_at=self.now
        )

    @staticmethod
    def _group(
        group_id: str, layout: str, children: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "kind": "group",
            "id": group_id,
            "layout": layout,
            "children": children,
        }

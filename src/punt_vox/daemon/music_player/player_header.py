"""``PlayerHeader`` -- the window above the tabs: what plays and its controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.transport_row import TransportRow

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.music_player.window_look import WindowLook
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["PlayerHeader"]

_COVER: Final = 300  # the side of the cover, a square, where its column has the room


@final
@dataclass(frozen=True, slots=True)
class PlayerHeader:
    """Stack the two lines, the bar and the controls, beside the cover if any."""

    view: PlayerView
    albums: tuple[Album, ...]
    track: TrackDetails | None  # None when no single track is known
    now: float  # the moment shown, on the clock the position was read by
    look: WindowLook

    def elements(self) -> list[dict[str, object]]:
        """Return the header's elements from top to bottom."""
        place = ControlsPlace.of(self.view, self.look.size)
        lines = [
            *NowPlayingBlock(self.view, self.albums, self.track).elements(),
            ProgressBar(place, self._position(), self.now, self.look.palette).to_dict(),
            TransportRow(self.view, self.look).to_dict(),
        ]
        cover = self.view.cover
        if cover is None:
            return lines
        side = min(_COVER, int(self.look.size.column))
        picture: dict[str, object] = {
            "kind": "image",
            "id": "music.cover",
            "path": str(cover),
            "width": side,
            "height": side,
        }
        beside = self._group("music.beside", "rows", lines)
        return [self._group("music.header", "columns", [picture, beside])]

    def _position(self) -> PlaybackPosition | None:
        """Return how far the track is, or its start until that has been read.

        The player has no file for a moment between two tracks. An empty bar with no
        length there would blink at every track change.
        """
        view, track = self.view, self.track
        if view.position is not None or track is None or view.trouble:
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

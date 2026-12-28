"""``PlayerHeader`` -- the window above the tabs: what plays and its controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final

from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.transport_row import TransportRow

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["PlayerHeader"]

_COVER: Final = 300  # the side of the cover, a square


@final
@dataclass(frozen=True, slots=True)
class PlayerHeader:
    """Stack the two lines, the bar and the controls, beside the cover if any."""

    view: PlayerView
    albums: tuple[Album, ...]
    track: TrackDetails | None  # None when no single track is known
    now: float  # the moment shown, on the clock the position was read by
    text_scale: float  # the user's text size as a multiple of lux's default one

    def elements(self) -> list[dict[str, object]]:
        """Return the header's elements from top to bottom."""
        place = ControlsPlace.of(self.view, self.text_scale)
        lines = [
            *NowPlayingBlock(self.view, self.albums, self.track).elements(),
            ProgressBar(place, self.view.position, self.now).to_dict(),
            TransportRow(self.view, self.text_scale).to_dict(),
        ]
        cover = self.view.cover
        if cover is None:
            return lines
        picture: dict[str, object] = {
            "kind": "image",
            "id": "music.cover",
            "path": str(cover),
            "width": _COVER,
            "height": _COVER,
        }
        beside = self._group("music.beside", "rows", lines)
        return [self._group("music.header", "columns", [picture, beside])]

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

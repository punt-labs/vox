"""``AlbumListScene`` -- the pure projection of (catalog, view) onto a lux scene.

Given the album roster and the :class:`PlayerView`, build the ``vox.music`` scene
from top to bottom: what plays, the transport controls, and the tabs. The lux
frame is already titled "Music", so the scene renders no heading of its own.

It is a deterministic, I/O-free function of its inputs: whatever had to be read
from disk was read before, off the render path. The table publishes a click on a
row and the controls publish a click on a control; :class:`LuxSubscription`
receives both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, final

from punt_lux.wire.model import TextElement
from punt_lux.wire.operations import FrameFlags, FrameSpec, RenderRequest

from punt_vox.daemon.music_player.album_table import AlbumTable
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.tab_bar import TabBar
from punt_vox.daemon.music_player.transport_row import TransportRow
from punt_vox.daemon.music_player.wire import MusicTab

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.album_roster import AlbumRoster
    from punt_vox.daemon.music_player.player_view import PlayerView

__all__ = ["AlbumListScene"]

_SCENE_ID = "vox.music"
_TITLE = "Music"
# The size the window opens at; the user's own resize is kept after that. Lux
# covers the top of a frame taller than the screen, so this fits a small laptop.
_SIZE = (682, 680)


@final
@dataclass(frozen=True, slots=True)
class AlbumListScene:
    """Project the catalog and the player view onto the ``vox.music`` scene.

    The :class:`PlaybackNotice` is a transient warning on a line of its own under the
    controls, so it moves none of them; when silent (the default) the line is empty,
    so the scene shape is the same whether or not a click failed. It is a value the
    projection carries, never a flag on the view, so :class:`PlayerView`'s invariants
    stay untouched -- and the projection stays a pure function of ``(roster, view,
    notice)``.
    """

    FRAME_ID: ClassVar[str] = _SCENE_ID

    roster: AlbumRoster
    view: PlayerView
    notice: PlaybackNotice = field(default_factory=PlaybackNotice.silent)

    def render_request(self) -> RenderRequest:
        """Return the whole scene: what plays, the controls, the tabs."""
        albums = AlbumTable(self.roster, self.view.album).to_dict()
        elements: list[dict[str, object]] = [
            *NowPlayingBlock(self.view, self.roster.albums).elements(),
            TransportRow(self.view).to_dict(),
            TextElement(id="music.status", content=self.notice.message).to_dict(),
            TabBar(((MusicTab.MUSIC, (albums,)),)).to_dict(),
        ]
        # The owner ends the frame, so the user's close reaches voxd and the window
        # stays closed through every later change until the Music entry reopens it.
        return RenderRequest(
            scene_id=_SCENE_ID,
            elements=elements,
            title=_TITLE,
            frame=FrameSpec(
                size=_SIZE,
                flags=FrameFlags(floating=True),
                lifetime="owned",
                end_action="owner",
            ),
        )

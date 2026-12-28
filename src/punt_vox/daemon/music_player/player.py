"""``MusicPlayer`` -- project voxd's active source onto the lux music scene.

The player is the daemon's :class:`ChangeListener`: on each notification it reads
the fresh status and catalog, builds the :class:`PlayerView` and the
:class:`AlbumListScene`, and hands the rendered scene to the publisher's mailbox.
Every entry point -- :meth:`notify_changed`, the failure presenters, and
:meth:`install` alike -- must return at once, since any of them can run on the
lux listener's event loop (a menu click, a hub handshake) as readily as the
control-channel single-writer. So every render reads the playing album's parts
from memory rather than the disk, and
:class:`~punt_vox.daemon.music_player.parts_refresh.PartsRefresher` reads the disk in
the background: paint from whatever is already known, and render again once a read has
ended.

While a track sounds, the player also renders once a second for the progress bar, but
only if the window is open. Only the bar differs then, so only the bar is sent.

Every projection is the same tree; only the *intent* differs. :meth:`notify_changed`
and the failure presenters refresh, so a parked window stays parked;
:meth:`install` is the one verb that shows, reached only from the Music menu
click.
"""

from __future__ import annotations

import logging
import secrets
import time
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.music_player.parts_refresh import PartsRefresher
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.progress_clock import ProgressClock
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.programs.track_details import TrackDetails

if TYPE_CHECKING:
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.daemon.music_player.ports import PlayerService, ScenePublisher
    from punt_vox.daemon.music_player.wire import MusicTab, TransportControl
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.nothing_to_play import PlayRefusal

__all__ = ["MusicPlayer"]

logger = logging.getLogger(__name__)

# Two daemons then share a row key once in millions of restarts.
_FIRST_COUNT_BITS: Final = 24


@final
class MusicPlayer:
    """Re-project the ``vox.music`` scene on every playback or catalog change.

    As the daemon's :class:`ChangeListener` it repaints silently on every state
    change; as the receive leg's :class:`ScenePresenter` it also repaints with a
    transient warning when a clicked album could not play, and
    installs the scene outright on the two triggers that mean the user asked to
    see the window.
    """

    __slots__ = (
        "_albums",
        "_clock",
        "_latest_notice",
        "_parts",
        "_publisher",
        "_row_clicks",
        "_service",
        "_view",
    )
    _service: PlayerService
    _publisher: ScenePublisher
    _parts: PartsRefresher
    # Moves the progress bar on while a track sounds.
    _clock: ProgressClock
    # The catalog as last rendered. A second that passes changes no album, so the bar
    # moves without reading the catalog again.
    _albums: tuple[Album, ...]
    # The notice a background refresh's resubmit must carry -- read fresh at
    # resubmit time (not the notice captured when the refresh was scheduled) so
    # a warning surfaced *after* scheduling is never clobbered by a refresh that
    # started before it, and a warning already cleared is never resurrected.
    _latest_notice: PlaybackNotice
    # How many album rows were clicked; the table's row keys change with it.
    _row_clicks: int
    # The last view rendered, which the next one follows from.
    _view: PlayerView

    def __new__(cls, service: PlayerService, publisher: ScenePublisher) -> Self:
        """Create a music player."""
        self = super().__new__(cls)
        self._service = service
        self._publisher = publisher
        self._parts = PartsRefresher(self._playing, self._repaint_from_cache)
        self._clock = ProgressClock(self._move_bar)
        self._albums = ()
        self._latest_notice = PlaybackNotice.silent()
        # Lux outlives voxd and holds the row the user clicked last by its key, so a
        # count from zero would give that key again and leave the row dead.
        self._row_clicks = secrets.randbits(_FIRST_COUNT_BITS)
        self._view = PlayerView.idle()
        return self

    def close(self) -> None:
        """Stop the clock and release the parts cache's thread at daemon shutdown.

        The pending notice goes with it: nothing repaints after shutdown, so a
        warning held back for the next render would never be shown.
        """
        self._clock.follow(None)
        self._parts.close()
        self._latest_notice = PlaybackNotice.silent()

    def notify_changed(self) -> None:
        """Re-project the scene from fresh status + catalog and submit it (silent).

        Non-blocking: builds the scene synchronously from the cached
        parts and hands it to the mailbox; the blocking push runs on the
        publisher's task, and the cache's own disk read runs on its own
        best-effort background task (never awaited here). Carrying the silent
        notice clears any warning a prior failed click had raised.
        """
        self._submit(self._service.catalog_albums(), PlaybackNotice.silent())

    @staticmethod
    def frame_id() -> str:
        """Return the frame the scene lands in, which a menu click reopens."""
        return AlbumListScene.FRAME_ID

    async def install(self) -> None:
        """Install a scene projected from the cached parts and schedule a refresh.

        Do not await disk refresh on the hub listener's event loop: doing so could
        starve its lease keepalive. The background refresh repaints when the parts land.
        """
        albums = self._service.catalog_albums()
        notice = PlaybackNotice.silent()
        self._latest_notice = notice
        self._publisher.reinstall(self._render(albums, notice))
        self._parts.schedule()

    def present_play_failure(self, album: AlbumId, reason: PlayRefusal) -> None:
        """Re-project the scene warning why ``album`` could not play (transient).

        A play that raised changed no daemon state, so the view is rebuilt from the
        unchanged status -- an idle play stays idle, preserving I2 -- and the warning
        rides beside it as the notice. The next legitimate change clears it.
        """
        albums = self._service.catalog_albums()
        self._submit(albums, PlaybackNotice.play_failed(album, reason, albums))

    def present_resolve_failure(self, anchor: str) -> None:
        """Re-project with a warning that ``anchor`` names no album (transient).

        Parallel to :meth:`present_play_failure`, but nothing resolved: the
        anchor was well-formed yet the catalog no longer holds it. The warning
        names the clicked anchor text, not an id, and the next legitimate change
        clears it.
        """
        self._submit(
            self._service.catalog_albums(), PlaybackNotice.resolve_failed(anchor)
        )

    def present_transport_failure(self, control: TransportControl) -> None:
        """Re-project the scene warning that ``control`` failed (transient)."""
        self._submit(
            self._service.catalog_albums(), PlaybackNotice.control_failed(control)
        )

    def select_tab(self, tab: MusicTab) -> None:
        """Pass on that the user clicked ``tab``; the scene itself has not changed."""
        self._publisher.select_tab(tab)

    def reconnected(self) -> None:
        """Pass on that lux is back, so a scene it missed is sent now."""
        self._publisher.reconnected()

    def release_row(self) -> None:
        """Give the rows new keys, so that the row the user clicked works again."""
        self._row_clicks += 1
        self._repaint_from_cache()

    def _submit(self, albums: tuple[Album, ...], notice: PlaybackNotice) -> None:
        """Project from ``albums`` and ``notice``; submit a refresh.

        Paints immediately from whatever :attr:`_parts` already holds -- a
        dict lookup, never a disk read, so this never blocks its caller -- and
        schedules the same background refresh :meth:`install` also triggers,
        converging once it lands. :meth:`install` does not call this: it
        installs (the whole scene) rather than merely refreshing, so it
        repeats this shape against ``reinstall`` instead of ``submit``.
        """
        self._latest_notice = notice
        self._publisher.submit(self._render(albums, notice))
        self._parts.schedule()

    def _render(
        self, albums: tuple[Album, ...], notice: PlaybackNotice
    ) -> RenderRequest:
        """Return the scene projected from fresh status, ``albums`` and ``notice``.

        The parts come from :attr:`_parts` -- a dict lookup, never a disk read --
        so this stays safe to call from the control-channel single-writer as well
        as the lux listener's event loop.
        """
        status = self._service.status(user_pause_only=True)
        self._view = view = self._view.following(status, albums)
        self._albums = albums
        self._clock.follow(view.position)
        return AlbumListScene(
            albums,
            view,
            self._tracks(),
            PartsState.UNREAD if view.album is None else self._parts.state(view.album),
            notice,
            self._row_clicks,
            time.monotonic(),
        ).render_request()

    def _tracks(self) -> tuple[TrackDetails, ...]:
        """Return what is known of the playing album's tracks: a number and a length."""
        album = self._view.album
        parts = () if album is None else self._parts.get(album)
        return tuple(
            TrackDetails(f"Track {number}", duration_ms=part.duration_ms)
            for number, part in enumerate(parts, 1)
        )

    def _playing(self) -> tuple[Album, ...]:
        """Return the one album that plays, or none if there is no single one."""
        albums = self._service.catalog_albums()
        return tuple(album for album in albums if album.id == self._view.album)

    def _move_bar(self) -> None:
        """Render again for the second that has passed, if anybody can see it."""
        if self._publisher.is_watched:
            self._publisher.submit(self._render(self._albums, self._latest_notice))

    def _repaint_from_cache(self) -> None:
        """Render again from what is known now, after a read ended or a row click.

        Reads the catalog and the notice fresh, like every other projection here,
        rather than reusing anything captured when a read was asked for -- that may be
        many seconds ago by now. So a warning raised since is not lost, and one already
        cleared does not come back.
        """
        self._publisher.submit(
            self._render(self._service.catalog_albums(), self._latest_notice)
        )

"""``MusicPlayer`` -- project voxd's active source onto the lux music scene.

The player is the daemon's :class:`ChangeListener`: on each notification it reads
the fresh status and catalog, builds the :class:`PlayerView` and the
:class:`AlbumListScene`, and hands the rendered scene to the publisher's mailbox.
Every entry point -- :meth:`notify_changed`, the failure presenters, and
:meth:`install` alike -- must return at once, since any of them can run on the
lux listener's event loop (a menu click, a hub handshake) as readily as the
control-channel single-writer. So every render reads the playing album's parts
from :class:`~punt_vox.daemon.music_player.parts_cache.PartsCache` rather than the
disk, and the live refresh that keeps the cache honest always runs as a
best-effort background task via :meth:`_schedule_parts_refresh`,
never awaited inline: paint from whatever is already known, refresh live in the
background, and resubmit once that refresh lands.

Every projection is the same tree; only the *intent* differs. :meth:`notify_changed`
and the failure presenters refresh, so a parked window stays parked;
:meth:`install` is the one verb that shows, reached only from the Music menu
click.
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.music_player.parts_cache import PartsCache
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.single_flight import SingleFlightRefresh

if TYPE_CHECKING:
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.daemon.music_player.ports import PlayerService, ScenePublisher
    from punt_vox.daemon.music_player.wire import MusicTab
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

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
        "_cache",
        "_latest_notice",
        "_publisher",
        "_refresher",
        "_row_clicks",
        "_service",
        "_view",
    )
    _service: PlayerService
    _publisher: ScenePublisher
    _cache: PartsCache
    # A background cache refresh is single-flighted: a burst of state changes --
    # one per completed Part -- must not queue an unbounded pile of overlapping
    # disk reads.
    _refresher: SingleFlightRefresh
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
        self._cache = PartsCache(self._repaint_from_cache)
        self._refresher = SingleFlightRefresh()
        self._latest_notice = PlaybackNotice.silent()
        # Lux outlives voxd and holds the row the user clicked last by its key, so a
        # count from zero would give that key again and leave the row dead.
        self._row_clicks = secrets.randbits(_FIRST_COUNT_BITS)
        self._view = PlayerView.idle()
        return self

    def close(self) -> None:
        """Release the parts cache's worker thread at daemon shutdown.

        The pending notice goes with it: nothing repaints after shutdown, so a
        warning held back for the next render would never be shown.
        """
        self._cache.close()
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
        self._schedule_parts_refresh()

    def present_play_failure(self, album: AlbumId) -> None:
        """Re-project the scene warning that ``album`` could not play (transient).

        A play that raised changed no daemon state, so the view is rebuilt from the
        unchanged status -- an idle play stays idle, preserving I2 -- and the warning
        rides beside it as the notice. The next legitimate change clears it.
        """
        albums = self._service.catalog_albums()
        self._submit(albums, PlaybackNotice.play_failed(album, albums))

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

    def present_transport_failure(self) -> None:
        """Re-project the scene silently after a refused transport control.

        A transport command (prev/next/pause/resume) names no album, so there is no
        per-album warning to raise; a plain re-push from the unchanged status keeps
        the scene truthful without a spurious notice.
        """
        self._submit(self._service.catalog_albums(), PlaybackNotice.silent())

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

        Paints immediately from whatever :attr:`_cache` already holds -- a
        dict lookup, never a disk read, so this never blocks its caller -- and
        schedules the same background refresh :meth:`install` also triggers,
        converging once it lands. :meth:`install` does not call this: it
        installs (the whole scene) rather than merely refreshing, so it
        repeats this shape against ``reinstall`` instead of ``submit``.
        """
        self._latest_notice = notice
        self._publisher.submit(self._render(albums, notice))
        self._schedule_parts_refresh()

    def _render(
        self, albums: tuple[Album, ...], notice: PlaybackNotice
    ) -> RenderRequest:
        """Return the scene projected from fresh status, ``albums`` and ``notice``.

        The parts come from :attr:`_cache` -- a dict lookup, never a disk read --
        so this stays safe to call from the control-channel single-writer as well
        as the lux listener's event loop.
        """
        status = self._service.status(user_pause_only=True)
        self._view = view = self._view.following(status, albums)
        parts = () if view.album is None else self._cache.get(view.album)
        return AlbumListScene(
            albums, view, parts, notice, self._row_clicks
        ).render_request()

    def _schedule_parts_refresh(self) -> None:
        """Best-effort: warm the cache off the hot path, then resubmit if it changes.

        Single-flighted via :attr:`_refresher`: a burst of state changes (one
        per completed Part) arriving while a refresh is in flight does not
        queue a second background task -- it marks a pending follow-up, and
        the run already in flight loops once more, immediately after it
        finishes, before releasing the guard. That follow-up is what makes a
        dropped call's effect not lost even when the drop lands mid-refresh,
        after :meth:`_refresh_parts` has already looked up what plays: the extra
        pass looks again, so an album that started partway through the run in
        flight gets its parts without waiting for some unrelated later change.
        """
        self._refresher.schedule(self._refresh_parts)

    async def _refresh_parts(self) -> None:
        """Refresh the cache from disk, off the control-channel writer entirely.

        Asks what plays at execution time, not when it was scheduled: a second
        ``schedule`` call is dropped while one is in flight, so the album that
        started since must be picked up here. Nothing is read while no single
        album plays.

        A failure here is logged and dropped by :meth:`_try_refresh_parts`. On
        success, resubmits with whatever notice is current at THIS moment --
        not the one captured at schedule time -- so a warning is never lost.
        """
        albums = self._service.catalog_albums()
        playing = tuple(album for album in albums if album.id == self._view.album)
        if not playing or not await self._try_refresh_parts(playing):
            return
        self._repaint_from_cache()

    def _repaint_from_cache(self) -> None:
        """Re-render from the cache after a refresh we had given up on landed.

        Handed to :class:`~punt_vox.daemon.music_player.parts_cache.
        PartsCache` at construction and called back on the event loop
        when a dispatch that outran its deadline finally commits its parts.
        Without it those parts are correct and invisible: the caller that
        timed out has already repainted from the stale cache, and on a quiet
        catalog nothing else ever schedules another refresh.

        Reads the catalog and the notice fresh, like every other projection
        here, rather than reusing anything captured when the refresh was
        dispatched -- that dispatch may be many seconds old by now.
        """
        self._publisher.submit(
            self._render(self._service.catalog_albums(), self._latest_notice)
        )

    async def _try_refresh_parts(self, albums: tuple[Album, ...]) -> bool:
        """Refresh :attr:`_cache`; log and report failure rather than raise.

        :meth:`_refresh_parts` is the sole caller -- :meth:`install`
        no longer reaches this method at all. It gets its own non-blocking
        behavior a different way: it never awaits a refresh inline, full
        stop, handing the live read to :meth:`_schedule_parts_refresh`
        the same background path :meth:`notify_changed` uses, so there is no
        refresh here for a fault to sink. This method's own contract is
        narrower: the ONE caller it does have must never see a refresh fault
        propagate and take down the background task that fired it -- a stale list
        of parts is a display nit, not a reason to crash the write path.

        Narrowed to ``(OSError, ValueError)`` on purpose, not a bare
        ``Exception``: both name a store-side data condition rather than a
        programmer bug -- ``OSError`` covers disk pressure, descriptor
        exhaustion, and a genuine read-level timeout; ``ValueError`` covers
        ``AlbumManifest.from_json`` rejecting a corrupt on-disk manifest
        record, which the store's own ``open()`` raises uncaught. A real bug
        (``AttributeError``, ``TypeError``) still propagates rather than being
        swallowed under the same log line and severity as store corruption.
        """
        try:
            await self._cache.serialized_refresh(albums)
        except (OSError, ValueError):
            logger.exception("music: could not read the parts of the playing album")
            return False
        return True

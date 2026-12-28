"""Tests for MusicPlayer: notify_changed projects fresh state and submits once.

An install shows and raises; a change refreshes and never installs.
No entry point -- ``notify_changed``, the
failure presenters, or ``install`` alike -- may block on disk for a track
count. All of them read
:class:`~punt_vox.daemon.music_player.track_count_cache.TrackCountCache` instead,
which is refreshed off the hot path via ``asyncio.to_thread`` and resubmits
once the refresh lands, so a render fired the instant a state change (or a
menu click, or a hub handshake) arrives can be a render or two behind the true
disk count, converging shortly after.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final

import pytest

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.music_player.track_count_cache import TrackCountCache
from punt_vox.daemon.music_player.wire import MusicTab
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.wire.operations import RenderRequest

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

# Upper bound on waiting for the scheduled background refresh to finish. A
# fixed sleep raced the refresh's worker thread and failed under a loaded
# full-suite run; waiting on the tasks themselves does not.
_SETTLE_TIMEOUT_SECONDS = 10.0


def _by_id(elements: list[dict[str, object]], elem_id: str) -> dict[str, object]:
    """Return the scene element with ``elem_id`` (the scene is a flat id-keyed list)."""
    # The album table is a child of its tab; everything else is at the top.
    tabs = cast(
        "list[dict[str, list[dict[str, object]]]]",
        next((e["tabs"] for e in elements if e["id"] == "music.tabs"), []),
    )
    inside = [child for tab in tabs for child in tab["children"]]
    return next(e for e in [*elements, *inside] if e["id"] == elem_id)


def _position_text(elements: list[dict[str, object]]) -> str:
    """Return the ``N of M`` cell from the now-playing position line."""
    return str(_by_id(elements, "music.now.position")["content"])


async def _settle() -> None:
    """Wait until every background task the player scheduled has finished."""
    current = asyncio.current_task()
    pending = {task for task in asyncio.all_tasks() if task is not current}
    if pending:
        await asyncio.wait(pending, timeout=_SETTLE_TIMEOUT_SECONDS)


@final
class _FakeService:
    """A PlayerService double returning a fixed status and catalog."""

    def __init__(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        self._status = status
        self._albums = albums

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        assert user_pause_only
        return self._status

    def catalog_albums(self) -> tuple[Album, ...]:
        return self._albums

    def set_albums(self, albums: tuple[Album, ...]) -> None:
        """Replace the catalog mid-test -- simulates an album joining live."""
        self._albums = albums


@final
class _CapturingPublisher:
    """A ScenePublisher double recording refreshes and installs separately.

    They are recorded apart because they mean different things on screen: an
    install replaces the whole tree, a refresh must leave focus and tab state
    alone.
    """

    def __init__(self) -> None:
        self.submitted: list[RenderRequest] = []
        self.installed: list[RenderRequest] = []
        self.tabs: list[MusicTab] = []

    def submit(self, request: RenderRequest) -> None:
        self.submitted.append(request)

    def select_tab(self, tab: MusicTab) -> None:
        self.tabs.append(tab)

    def reinstall(self, request: RenderRequest) -> None:
        self.installed.append(request)


async def test_notify_changed_projects_the_playing_scene_and_submits_once(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Techno Mix")
    service = _FakeService(playing_of(album, 1, 3), (album,))
    publisher = _CapturingPublisher()

    MusicPlayer(service, publisher).notify_changed()

    assert len(publisher.submitted) == 1
    elements = publisher.submitted[0].elements
    assert publisher.submitted[0].scene_id == "vox.music"
    assert "Techno Mix" in str(_by_id(elements, "music.now.album")["content"])
    assert _position_text(elements) == "1 of 3"
    await _settle()  # let the background refresh this scheduled drain cleanly


async def test_notify_changed_projects_the_idle_scene(album_of: AlbumFactory) -> None:
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    publisher = _CapturingPublisher()

    MusicPlayer(service, publisher).notify_changed()

    elements = publisher.submitted[0].elements
    assert _by_id(elements, "music.now.album")["content"] == "### Choose your vibe"
    assert _position_text(elements) == "1 album"
    await _settle()  # let the background refresh this scheduled drain cleanly


async def test_present_play_failure_surfaces_the_warning_then_a_change_clears_it(
    album_of: AlbumFactory,
) -> None:
    # A play that could not run shows its warning in the status slot; the failure
    # left the daemon idle, so the now-playing line still reads idle (I2 holds). The
    # next legitimate change repaints silently and clears the warning in place.
    album = album_of("aa11bb", name="Techno Mix")
    service = _FakeService(ProgramStatus.idle(), (album,))
    publisher = _CapturingPublisher()
    player = MusicPlayer(service, publisher)

    player.present_play_failure(AlbumId("aa11bb"))

    failed = publisher.submitted[-1].elements
    assert _by_id(failed, "music.now.album")["content"] == "### Choose your vibe"  # I2
    assert _by_id(failed, "music.status") == {
        "kind": "text",
        "id": "music.status",
        "content": "⚠ couldn't play Techno Mix — it has no tracks yet",
    }

    player.notify_changed()
    cleared = publisher.submitted[-1].elements
    assert _by_id(cleared, "music.status")["content"] == ""  # cleared in place
    await _settle()  # let the background refresh this scheduled drain cleanly


async def test_present_play_failure_keeps_now_playing_when_a_source_plays(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # A failed switch to a vanished album leaves the current source playing, so the
    # warning and a live now-playing coexist -- I2 (now-playing present iff playing).
    playing = album_of("aa11bb", name="Techno Mix")
    service = _FakeService(playing_of(playing, 2, 3), (playing,))
    publisher = _CapturingPublisher()

    MusicPlayer(service, publisher).present_play_failure(AlbumId("ff99ee"))

    elements = publisher.submitted[-1].elements
    assert "Techno Mix" in str(_by_id(elements, "music.now.album")["content"])  # I2
    assert _position_text(elements) == "2 of 3"
    assert (
        _by_id(elements, "music.status")["content"]
        == "⚠ couldn't play ff99ee — no longer in the crate"
    )
    await _settle()  # let the background refresh this scheduled drain cleanly


class TestInstallVersusRefresh:
    async def test_a_change_refreshes_and_never_installs(
        self, album_of: AlbumFactory
    ) -> None:
        publisher = _CapturingPublisher()
        service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))

        MusicPlayer(service, publisher).notify_changed()

        assert len(publisher.submitted) == 1
        assert publisher.installed == []  # no install on a state change
        await _settle()  # let the background refresh this scheduled drain cleanly

    async def test_install_installs_and_never_refreshes(
        self, album_of: AlbumFactory
    ) -> None:
        publisher = _CapturingPublisher()
        service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))

        await MusicPlayer(service, publisher).install()

        assert len(publisher.installed) == 1
        assert publisher.submitted == []

    async def test_a_refused_click_refreshes_because_the_user_is_already_here(
        self, album_of: AlbumFactory
    ) -> None:
        # The user clicked *inside* this window, so it is already in front of
        # them; the warning belongs in place, patched onto that tree, not in a
        # reinstall.
        publisher = _CapturingPublisher()
        service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
        player = MusicPlayer(service, publisher)

        player.present_play_failure(AlbumId("aa11bb"))
        player.present_resolve_failure("Ghost")
        player.present_transport_failure()

        assert len(publisher.submitted) == 3
        assert publisher.installed == []
        await _settle()  # let the background refresh this scheduled drain cleanly


class TestInstallSurvivesARefreshFailure:
    """A failed cache refresh must not sink the background task or prevent a later
    retry.
    """

    async def test_install_still_shows_the_window_when_the_refresh_fails(
        self, album_of: AlbumFactory
    ) -> None:
        # TrackCountCache._refresh propagates any non-LookupError fault. install()
        # no longer awaits the refresh at all -- it paints from the cache and
        # backgrounds the refresh via _schedule_track_count_refresh -- so an
        # OSError (disk pressure, fd exhaustion) surfacing there can never sink
        # the window install() already showed; only the background resubmit is
        # skipped, exactly as :meth:`_try_refresh_cache` already guarantees for
        # every other caller.
        album = album_of("aa11bb", name="Techno Mix", fails_with=OSError("EMFILE"))
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        await player.install()  # must not raise

        assert len(publisher.installed) == 1
        await _settle()  # let the background refresh fail and be dropped cleanly

    async def test_install_still_shows_the_window_on_a_corrupt_manifest(
        self, album_of: AlbumFactory
    ) -> None:
        # A corrupt on-disk manifest surfaces as ValueError (AlbumManifest.
        # from_json's documented contract), not OSError -- _try_refresh_cache
        # must catch both, or the background refresh's own task would raise
        # unretrieved.
        album = album_of(
            "aa11bb", name="Techno Mix", fails_with=ValueError("corrupt manifest")
        )
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        await player.install()  # must not raise

        assert len(publisher.installed) == 1
        await _settle()  # let the background refresh fail and be dropped cleanly

    async def test_a_real_bug_propagates_out_of_the_background_refresh_itself(
        self, album_of: AlbumFactory
    ) -> None:
        # _try_refresh_cache narrows its except clause to (OSError, ValueError)
        # on purpose, because those two name a store-side data condition, not a
        # programmer bug -- exercised directly against _refresh_track_counts,
        # since install() no longer awaits it: both install() and
        # notify_changed() now fire it as the same background task via
        # SingleFlightRefresh, which catches broad Exception itself (logging it)
        # so nothing awaits this coroutine directly in production. Calling it
        # here bypasses that wrapper to prove the narrow except still lets a
        # real bug (AttributeError, TypeError) propagate rather than being
        # swallowed under the same log line as store corruption.
        album = album_of("aa11bb", name="Techno Mix", fails_with=AttributeError("boom"))
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        with pytest.raises(AttributeError, match="boom"):
            await player._refresh_track_counts()

        assert publisher.submitted == []  # never reached the resubmit step

    async def test_a_warning_install_clears_is_not_resurrected_by_a_refresh_in_flight(
        self, album_of: AlbumFactory
    ) -> None:
        # notify_changed schedules a background refresh; before it lands, a
        # failed click raises a warning. install() (the menu click) then clears
        # it in the scene -- and must update _latest_notice too, or the
        # background refresh's resubmit (which reads _latest_notice fresh at
        # its own execution time, not the notice captured at schedule time)
        # brings the warning back right after the click just cleared it.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()  # schedules a background refresh (not yet run)
        player.present_resolve_failure("Ghost")  # raises a warning before it lands
        warned = _by_id(publisher.submitted[-1].elements, "music.status")["content"]
        assert warned == "⚠ couldn't play Ghost — no longer in the crate"

        await player.install()
        cleared = _by_id(publisher.installed[-1].elements, "music.status")["content"]
        assert cleared == ""  # the click clears it

        await _settle()  # let the in-flight background refresh resubmit
        resubmitted = _by_id(publisher.submitted[-1].elements, "music.status")[
            "content"
        ]
        assert resubmitted == ""  # never resurrected


class TestTrackCountsNeverBlockTheHotPath:
    """Disk reads must not run inline on a render path that holds the live hub's
    event loop.
    """

    async def test_notify_changed_never_blocks_on_the_live_read(
        self, album_of: AlbumFactory
    ) -> None:
        # The immediate render -- before any background refresh has had a
        # chance to run -- reads the cache's default (zero), not the disk.
        # That is the whole point: notify_changed returns without waiting on
        # anything the store's disk access could stall on.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()

        assert _by_id(publisher.submitted[0].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 0]
        ]
        await _settle()  # let the background refresh this scheduled drain cleanly

    async def test_notify_changed_schedules_a_background_cache_refresh(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Patched at the class level -- the method MusicPlayer itself calls
        # on its cache -- rather than reaching two objects deep through
        # player._cache to identity-check a private method it never calls
        # directly. Whether that refresh runs off the event loop via
        # asyncio.to_thread is TrackCountCache's own contract, proved in
        # test_track_count_cache.py; this test only owns MusicPlayer's side
        # of the collaboration: that a state change schedules one.
        calls: list[tuple[Album, ...]] = []
        real_refresh = TrackCountCache.serialized_refresh

        async def _spying_refresh(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()
        await _settle()

        assert calls == [(album,)]

    async def test_the_background_refresh_resubmits_with_the_live_count(
        self, album_of: AlbumFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()
        await _settle()

        assert _by_id(publisher.submitted[-1].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 9]
        ]

    async def test_a_background_refresh_never_clobbers_a_warning_raised_after_it(
        self, album_of: AlbumFactory
    ) -> None:
        # notify_changed schedules a refresh; before it lands, a click fails
        # and raises a warning. The refresh's resubmit must carry that warning
        # forward, not silently wipe it back to the silent notice it started
        # with.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()
        player.present_resolve_failure("Ghost")
        await _settle()

        elements = publisher.submitted[-1].elements
        status = _by_id(elements, "music.status")["content"]
        assert status == "⚠ couldn't play Ghost — no longer in the crate"
        # The count still converged even though the refresh in flight was
        # scheduled by notify_changed, not by the failure that followed it.
        assert _by_id(elements, "music.albums")["rows"] == [["Techno Mix", "techno", 9]]

    async def test_a_burst_of_changes_collapses_to_one_run_plus_one_follow_up(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # One per completed Part could mean many notify_changed calls in a
        # row; every one after the first coalesces into a single pending
        # follow-up while a refresh is already in flight, rather than
        # queueing an unbounded pile of disk reads. Three calls in a row
        # (the first starts a run, the second and third coalesce into one
        # pending flag) settle to exactly TWO scheduled refreshes -- the
        # run in flight, then its one follow-up -- never three, and never
        # just one (see test_single_flight.py for SingleFlightRefresh's own
        # coalescing guarantee; only a spy on the scheduled work itself, as
        # here, can tell two dispatches from three).
        calls: list[tuple[Album, ...]] = []
        real_refresh = TrackCountCache.serialized_refresh

        async def _spying_refresh(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        player.notify_changed()
        player.notify_changed()
        player.notify_changed()
        await _settle()

        assert len(calls) == 2

    async def test_an_album_added_during_an_in_flight_refresh_is_not_stuck_at_zero(
        self, album_of: AlbumFactory
    ) -> None:
        # The catalog must be captured when the refresh runs, not when it is scheduled.
        # SingleFlightRefresh drops concurrent requests; a stale capture would leave
        # newly added albums at zero until another change signal.
        kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=3)
        added = album_of("cc22dd", name="Added", tracks=0, on_disk=5)
        service = _FakeService(ProgramStatus.idle(), (kept,))
        publisher = _CapturingPublisher()
        player = MusicPlayer(service, publisher)

        player.notify_changed()  # schedules a refresh over catalog {kept}
        service.set_albums((kept, added))  # added joins before the run executes
        player.notify_changed()  # dropped: a refresh is already in flight
        await _settle()  # let the in-flight refresh land and resubmit

        assert _by_id(publisher.submitted[-1].elements, "music.albums")["rows"] == [
            ["Kept", "techno", 3],
            ["Added", "techno", 5],  # not stuck at 0
        ]

    async def test_an_album_added_mid_refresh_is_not_left_stale_by_a_coalesced_call(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The drop window that matters isn't just the gap
        # between notify_changed calls -- it spans the ENTIRE in-flight run,
        # including while _try_refresh_cache is awaiting the (here, slowed)
        # disk read. Sequence: notify_changed schedules a refresh over catalog
        # {kept} and its disk read starts (blocked on slow_event); ``added``
        # joins the catalog while that read is still in flight; a second
        # notify_changed arrives and is coalesced (SingleFlightRefresh marks
        # it pending, since a run is still executing) rather than starting a
        # second task. Before the pending-rerun fix, the in-flight run's
        # resubmit would land using the STALE {kept}-only snapshot it read
        # before the drop, and nothing would ever reschedule another refresh --
        # ``added`` would be missing from the roster indefinitely. The fix
        # makes SingleFlightRefresh loop once more after the stale resubmit,
        # picking up the live catalog and landing ``added`` too.
        kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=3)
        added = album_of("cc22dd", name="Added", tracks=0, on_disk=5)
        service = _FakeService(ProgramStatus.idle(), (kept,))
        publisher = _CapturingPublisher()
        player = MusicPlayer(service, publisher)

        slow_event = asyncio.Event()
        real_refresh = TrackCountCache.serialized_refresh

        async def _slow_refresh(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            await slow_event.wait()
            await real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "serialized_refresh", _slow_refresh)

        player.notify_changed()  # schedules a refresh; its disk read blocks
        await asyncio.sleep(0)  # let the run start and reach the blocked read

        service.set_albums((kept, added))  # added joins mid-refresh
        player.notify_changed()  # coalesced: a run is already in flight

        slow_event.set()  # let the blocked (stale-catalog) read complete
        await _settle()  # the stale resubmit lands, then the follow-up runs

        assert _by_id(publisher.submitted[-1].elements, "music.albums")["rows"] == [
            ["Kept", "techno", 3],
            ["Added", "techno", 5],  # not left stale by the mid-flight drop
        ]

    async def test_install_schedules_a_background_cache_refresh(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # install() no longer awaits the refresh inline -- it fires the exact
        # same background path notify_changed() uses. See
        # test_notify_changed_schedules_a_background_cache_refresh above for why
        # this patches TrackCountCache.serialized_refresh (a method MusicPlayer
        # calls directly) instead of reaching through player._cache.
        calls: list[tuple[Album, ...]] = []
        real_refresh = TrackCountCache.serialized_refresh

        async def _spying_refresh(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=4)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        await player.install()
        await _settle()

        assert calls == [(album,)]

    async def test_a_menu_click_shows_the_cached_count_at_once_then_converges(
        self, album_of: AlbumFactory
    ) -> None:
        # install() must never block on the disk read: the
        # immediate install carries whatever _cache already holds -- the default
        # zero, since nothing has refreshed it yet -- and the live count only
        # lands a beat later once the background refresh resubmits.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=4)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        await player.install()

        assert _by_id(publisher.installed[0].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 0]
        ]
        assert publisher.submitted == []  # the background refresh hasn't landed yet

        await _settle()

        assert _by_id(publisher.submitted[-1].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 4]
        ]

    async def test_install_does_not_wait_on_a_slow_disk_read(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A disk read must not stall the event loop handling hub handshakes and clicks.
        # A timeout much shorter than the blocked refresh proves install returns without
        # waiting for disk.
        slow_event = asyncio.Event()
        real_refresh = TrackCountCache.serialized_refresh

        async def _slow_refresh(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            await slow_event.wait()
            await real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "serialized_refresh", _slow_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(ProgramStatus.idle(), (album,)), publisher)

        await asyncio.wait_for(player.install(), timeout=0.2)

        assert len(publisher.installed) == 1
        assert _by_id(publisher.installed[0].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 0]  # the cache's stale default, shown at once
        ]

        slow_event.set()  # let the background refresh actually run
        await _settle()

        assert _by_id(publisher.submitted[-1].elements, "music.albums")["rows"] == [
            ["Techno Mix", "techno", 9]  # corrected a beat later, in the background
        ]


async def test_an_album_the_disk_read_fails_for_keeps_its_row_at_zero(
    album_of: AlbumFactory,
) -> None:
    # A LookupError during the background refresh (the store's documented
    # delete contract) drops the album from the CACHE, not from the render:
    # the catalog decides which albums exist at all now (it already excludes a
    # deleted album synchronously, in the same call that deletes its
    # directory -- see Library.remove), so this only means the row keeps its
    # default zero count instead of the whole row vanishing or the background
    # refresh crashing.
    kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=3)
    gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
    publisher = _CapturingPublisher()
    player = MusicPlayer(_FakeService(ProgramStatus.idle(), (kept, gone)), publisher)

    player.notify_changed()
    await _settle()

    elements = publisher.submitted[-1].elements
    assert _by_id(elements, "music.albums")["rows"] == [
        ["Kept", "techno", 3],
        ["Gone", "techno", 0],
    ]
    assert _by_id(elements, "music.now.position")["content"] == "2 albums"


def test_a_clicked_tab_is_passed_on_without_a_new_scene(album_of: AlbumFactory) -> None:
    publisher = _CapturingPublisher()
    player = MusicPlayer(
        _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),)), publisher
    )

    player.select_tab(MusicTab.MUSIC)

    assert publisher.tabs == [MusicTab.MUSIC]
    assert publisher.submitted == []

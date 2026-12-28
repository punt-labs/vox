"""Tests for MusicPlayer: notify_changed projects fresh state and submits once.

An install shows and raises; a change refreshes and never installs.
No entry point -- ``notify_changed``, the
failure presenters, or ``install`` alike -- may block on disk for the playing
album's parts. All of them read
:class:`~punt_vox.daemon.music_player.parts_cache.PartsCache` instead,
which is refreshed off the hot path via ``asyncio.to_thread`` and resubmits
once the refresh lands, so a render fired the instant a state change (or a
menu click, or a hub handshake) arrives can be a render or two behind the true
disk, converging shortly after.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, cast, final

import pytest

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.parts_cache import PartsCache
from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.music_player.wire import MusicTab, TransportControl
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import PlayRefusal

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


def _files_listed(request: RenderRequest) -> list[object]:
    """Return the file names the Playing tab lists."""
    rows = cast("list[list[object]]", _by_id(request.elements, "music.playing")["rows"])
    return [row[1] for row in rows]


def _album_keys(request: RenderRequest) -> list[object]:
    """Return the key cell of every row of the album table."""
    rows = cast("list[list[object]]", _by_id(request.elements, "music.albums")["rows"])
    return [row[0] for row in rows]


def _files(count: int) -> list[object]:
    """Return the names of an album's first ``count`` files."""
    return [f"{n:03d}.mp3" for n in range(1, count + 1)]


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

    def now(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        """Change what plays and the catalog mid-test, as a live daemon does."""
        self._status = status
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

    def reconnected(self) -> None:
        return None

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

    player.present_play_failure(AlbumId("aa11bb"), PlayRefusal.EMPTY)

    failed = publisher.submitted[-1].elements
    assert _by_id(failed, "music.now.album")["content"] == "### Choose your vibe"  # I2
    assert _by_id(failed, "music.status") == {
        "kind": "text",
        "id": "music.status",
        "content": "⚠ couldn't play Techno Mix — it has no finished tracks",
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

    MusicPlayer(service, publisher).present_play_failure(
        AlbumId("ff99ee"), PlayRefusal.MISSING
    )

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

        player.present_play_failure(AlbumId("aa11bb"), PlayRefusal.EMPTY)
        player.present_resolve_failure("Ghost")
        player.present_transport_failure(TransportControl.PAUSE)

        assert len(publisher.submitted) == 3
        assert publisher.installed == []
        await _settle()  # let the background refresh this scheduled drain cleanly


class TestInstallSurvivesARefreshFailure:
    """A failed cache refresh must not sink the background task or prevent a later
    retry.
    """

    async def test_install_still_shows_the_window_when_the_refresh_fails(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # PartsCache._refresh propagates any non-LookupError fault. install()
        # no longer awaits the refresh at all -- it paints from the cache and
        # backgrounds the refresh via _schedule_parts_refresh -- so an
        # OSError (disk pressure, fd exhaustion) surfacing there can never sink
        # the window install() already showed; only the background resubmit is
        # skipped, exactly as :meth:`_try_refresh_parts` already guarantees for
        # every other caller.
        album = album_of("aa11bb", name="Techno Mix", fails_with=OSError("EMFILE"))
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        await player.install()  # must not raise

        assert len(publisher.installed) == 1
        await _settle()  # let the background refresh fail and be dropped cleanly

    async def test_install_still_shows_the_window_on_a_corrupt_manifest(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # A corrupt on-disk manifest surfaces as ValueError (AlbumManifest.
        # from_json's documented contract), not OSError -- _try_refresh_parts
        # must catch both, or the background refresh's own task would raise
        # unretrieved.
        album = album_of(
            "aa11bb", name="Techno Mix", fails_with=ValueError("corrupt manifest")
        )
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        await player.install()  # must not raise

        assert len(publisher.installed) == 1
        await _settle()  # let the background refresh fail and be dropped cleanly

    async def test_a_real_bug_propagates_out_of_the_background_refresh_itself(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # _try_refresh_parts narrows its except clause to (OSError, ValueError)
        # on purpose, because those two name a store-side data condition, not a
        # programmer bug -- exercised directly against _refresh_parts,
        # since install() no longer awaits it: both install() and
        # notify_changed() now fire it as the same background task via
        # SingleFlightRefresh, which catches broad Exception itself (logging it)
        # so nothing awaits this coroutine directly in production. Calling it
        # here bypasses that wrapper to prove the narrow except still lets a
        # real bug (AttributeError, TypeError) propagate rather than being
        # swallowed under the same log line as store corruption.
        album = album_of("aa11bb", name="Techno Mix", fails_with=AttributeError("boom"))
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()  # renders the album, whose parts are read below
        await _settle()

        with pytest.raises(AttributeError, match="boom"):
            await player._refresh_parts()

        assert len(publisher.submitted) == 1  # never reached the resubmit step

    async def test_a_warning_install_clears_is_not_resurrected_by_a_refresh_in_flight(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # notify_changed schedules a background refresh; before it lands, a
        # failed click raises a warning. install() (the menu click) then clears
        # it in the scene -- and must update _latest_notice too, or the
        # background refresh's resubmit (which reads _latest_notice fresh at
        # its own execution time, not the notice captured at schedule time)
        # brings the warning back right after the click just cleared it.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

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


class TestPartsNeverBlockTheHotPath:
    """Disk reads must not run inline on a render path that holds the live hub's
    event loop.
    """

    async def test_notify_changed_never_blocks_on_the_live_read(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # The immediate render -- before any background refresh has had a
        # chance to run -- reads the cache's default (no parts), not the disk.
        # That is the whole point: notify_changed returns without waiting on
        # anything the store's disk access could stall on.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()

        assert _files_listed(publisher.submitted[0]) == _files(0)
        await _settle()  # let the background refresh this scheduled drain cleanly

    async def test_notify_changed_schedules_a_background_cache_refresh(
        self,
        album_of: AlbumFactory,
        playing_of: PlayingFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Patched at the class level -- the method MusicPlayer itself calls
        # on its cache -- rather than reaching two objects deep through
        # player._cache to identity-check a private method it never calls
        # directly. Whether that refresh runs off the event loop via
        # asyncio.to_thread is PartsCache's own contract, proved in
        # test_parts_cache.py; this test only owns MusicPlayer's side
        # of the collaboration: that a state change schedules one.
        calls: list[tuple[Album, ...]] = []
        real_refresh = PartsCache.serialized_refresh

        async def _spying_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()
        await _settle()

        assert calls == [(album,)]

    async def test_the_background_refresh_resubmits_with_the_live_parts(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()
        await _settle()

        assert _files_listed(publisher.submitted[-1]) == _files(9)

    async def test_a_background_refresh_never_clobbers_a_warning_raised_after_it(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # notify_changed schedules a refresh; before it lands, a click fails
        # and raises a warning. The refresh's resubmit must carry that warning
        # forward, not silently wipe it back to the silent notice it started
        # with.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()
        player.present_resolve_failure("Ghost")
        await _settle()

        elements = publisher.submitted[-1].elements
        status = _by_id(elements, "music.status")["content"]
        assert status == "⚠ couldn't play Ghost — no longer in the crate"
        # The parts still converged even though the refresh in flight was
        # scheduled by notify_changed, not by the failure that followed it.
        assert _files_listed(publisher.submitted[-1]) == _files(9)

    async def test_a_burst_of_changes_collapses_to_one_run_plus_one_follow_up(
        self,
        album_of: AlbumFactory,
        playing_of: PlayingFactory,
        monkeypatch: pytest.MonkeyPatch,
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
        real_refresh = PartsCache.serialized_refresh

        async def _spying_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        player.notify_changed()
        player.notify_changed()
        player.notify_changed()
        await _settle()

        assert len(calls) == 2

    async def test_an_album_started_before_the_read_runs_is_the_one_that_is_read(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # What plays must be looked up when the refresh runs, not when it is
        # scheduled: a request made meanwhile is dropped, so a captured album would
        # leave the new one without its parts until some later change.
        first = album_of("aa11bb", name="First", tracks=0, on_disk=3)
        second = album_of("cc22dd", name="Second", tracks=0, on_disk=5)
        albums = (first, second)
        service = _FakeService(playing_of(first, 1, 3), albums)
        publisher = _CapturingPublisher()
        player = MusicPlayer(service, publisher)

        player.notify_changed()
        service.now(playing_of(second, 1, 5), albums)
        player.notify_changed()
        await _settle()

        assert _files_listed(publisher.submitted[-1]) == _files(5)

    async def test_an_album_started_during_a_read_gets_its_parts_too(
        self,
        album_of: AlbumFactory,
        playing_of: PlayingFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The read of the first album is held while the second one starts. The
        # request that announces the second is dropped, so the run in flight has to
        # loop once more, or the second album's list would stay empty.
        first = album_of("aa11bb", name="First", tracks=0, on_disk=3)
        second = album_of("cc22dd", name="Second", tracks=0, on_disk=5)
        albums = (first, second)
        service = _FakeService(playing_of(first, 1, 3), albums)
        publisher = _CapturingPublisher()
        player = MusicPlayer(service, publisher)
        slow_event = asyncio.Event()
        real_refresh = PartsCache.serialized_refresh

        async def _slow_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            await slow_event.wait()
            await real_refresh(self, albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _slow_refresh)

        player.notify_changed()
        await asyncio.sleep(0)  # let the run start and reach the held read
        service.now(playing_of(second, 1, 5), albums)
        player.notify_changed()
        slow_event.set()
        await _settle()

        assert _files_listed(publisher.submitted[-1]) == _files(5)

    async def test_nothing_is_read_while_nothing_or_several_albums_play(
        self,
        album_of: AlbumFactory,
        radio_of: Callable[[int, int], ProgramStatus],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[tuple[Album, ...]] = []

        async def _spying_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            calls.append(albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb")
        for status in (ProgramStatus.idle(), radio_of(5, 36)):
            MusicPlayer(
                _FakeService(status, (album,)), _CapturingPublisher()
            ).notify_changed()
            await _settle()

        assert calls == []

    async def test_install_schedules_a_background_cache_refresh(
        self,
        album_of: AlbumFactory,
        playing_of: PlayingFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # install() no longer awaits the refresh inline -- it fires the exact
        # same background path notify_changed() uses. See
        # test_notify_changed_schedules_a_background_cache_refresh above for why
        # this patches PartsCache.serialized_refresh (a method MusicPlayer
        # calls directly) instead of reaching through player._cache.
        calls: list[tuple[Album, ...]] = []
        real_refresh = PartsCache.serialized_refresh

        async def _spying_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            calls.append(albums)
            await real_refresh(self, albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _spying_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=4)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        await player.install()
        await _settle()

        assert calls == [(album,)]

    async def test_a_menu_click_shows_the_cached_parts_at_once_then_converges(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # install() must never block on the disk read: the
        # immediate install carries whatever _cache already holds -- the default
        # none, since nothing has refreshed it yet -- and the live parts only
        # land a beat later once the background refresh resubmits.
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=4)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        await player.install()

        assert _files_listed(publisher.installed[0]) == _files(0)
        assert publisher.submitted == []  # the background refresh hasn't landed yet

        await _settle()

        assert _files_listed(publisher.submitted[-1]) == _files(4)

    async def test_install_does_not_wait_on_a_slow_disk_read(
        self,
        album_of: AlbumFactory,
        playing_of: PlayingFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # A disk read must not stall the event loop handling hub handshakes and clicks.
        # A timeout much shorter than the blocked refresh proves install returns without
        # waiting for disk.
        slow_event = asyncio.Event()
        real_refresh = PartsCache.serialized_refresh

        async def _slow_refresh(self: PartsCache, albums: tuple[Album, ...]) -> None:
            await slow_event.wait()
            await real_refresh(self, albums)

        monkeypatch.setattr(PartsCache, "serialized_refresh", _slow_refresh)
        album = album_of("aa11bb", name="Techno Mix", tracks=0, on_disk=9)
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 9), (album,)), publisher)

        await asyncio.wait_for(player.install(), timeout=0.2)

        assert len(publisher.installed) == 1
        assert _files_listed(publisher.installed[0]) == _files(0)

        slow_event.set()  # let the background refresh actually run
        await _settle()

        assert _files_listed(publisher.submitted[-1]) == _files(9)


async def test_finding_6_an_album_deleted_while_it_plays_keeps_its_name_and_parts(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The part that is sounding plays to its end, and until then the window goes on
    # showing the album, although the catalog and the disk no longer have it and the
    # daemon can no longer give a position in it.
    album = album_of("aa11bb", name="Night Drive", on_disk=3)
    other = album_of("cc22dd", name="Deep Flow")
    status = playing_of(album, 2, 3)
    service = _FakeService(status, (album, other))
    publisher = _CapturingPublisher()
    player = MusicPlayer(service, publisher)
    player.notify_changed()
    await _settle()

    service.now(replace(status, now_playing=None), (other,))
    player.notify_changed()
    await _settle()

    shown = publisher.submitted[-1]
    assert _by_id(shown.elements, "music.now.album")["content"] == "### Night Drive"
    assert _position_text(shown.elements) == "2 of 3"
    assert _files_listed(shown) == _files(3)


async def test_an_album_the_disk_no_longer_has_is_not_an_error(
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The catalog can lag the disk for a moment; the window then lists no parts.
    gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
    publisher = _CapturingPublisher()

    MusicPlayer(
        _FakeService(playing_of(gone, 1, 3), (gone,)), publisher
    ).notify_changed()
    await _settle()

    assert _files_listed(publisher.submitted[-1]) == []
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_a_clicked_tab_is_passed_on_without_a_new_scene(album_of: AlbumFactory) -> None:
    publisher = _CapturingPublisher()
    player = MusicPlayer(
        _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),)), publisher
    )

    player.select_tab(MusicTab.MUSIC)

    assert publisher.tabs == [MusicTab.MUSIC]
    assert publisher.submitted == []


async def test_a_new_daemon_gives_the_rows_keys_no_other_daemon_gave_them(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # Lux outlives voxd and holds the last clicked row selected by its key. With that
    # key back after a restart, a click on the row would never be reported.
    album = album_of("aa11bb", name="Night Drive")
    keys: list[object] = []
    for _ in range(2):
        publisher = _CapturingPublisher()
        player = MusicPlayer(_FakeService(playing_of(album, 1, 3), (album,)), publisher)
        player.release_row()
        keys.append(_album_keys(publisher.submitted[-1]))
        await _settle()

    assert keys[0] != keys[1]


async def test_finding_3_a_clicked_row_gets_a_new_key_and_keeps_the_warning(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The row of the album that plays has to work again after each click, and so
    # does the row of an album that was just refused, whose warning must stay.
    album = album_of("aa11bb", name="Night Drive")
    service = _FakeService(playing_of(album, 1, 3), (album,))
    publisher = _CapturingPublisher()
    player = MusicPlayer(service, publisher)
    player.present_resolve_failure("Ghost")

    player.release_row()

    before, after = publisher.submitted[-2:]
    assert _album_keys(before) != _album_keys(after)
    warning = _by_id(after.elements, "music.status")["content"]
    assert warning == "⚠ couldn't play Ghost — no longer in the crate"
    await _settle()

"""Behavioral tests for the mpv playback loop.

Every test drives the REAL loop + the REAL ControlChannel consumer with a fake
:class:`Player` whose ended-futures and control calls the test observes.
Assertions are on what the loop actually *loaded* -- a different part on the end
of a part (auto-advance is a real, listened-to transition), the current part
replayed after a crash (I6), the load honouring the paused flag on a reload
(Fork B / I6), the ``eof``-before-pause guard (Z ``T3``), and the process
stopped on off -- never on removed internals. The crash tests assert the modeled
invariants by name: I7 (a crash resolves the loop's await -- no test hangs),
single-loadfile-ownership (the fake sees ``play`` only from the loop, never a
supervisor), and I6 (a crash while paused replays paused).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.mpv_event import EndFileReason
from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs import Part
from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.loop import ProgramLoop
from punt_vox.daemon.programs.playback_choices import PlaybackChoices
from punt_vox.daemon.programs.playback_health import PlaybackHealth
from punt_vox.daemon.programs.playback_signal import StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.transport import Transport

from ._mpv_fakes import FakePlayer, FakePlayHandle
from .conftest import FakeSleeper, GrowingShelf

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import pytest

    from punt_vox.daemon.programs.playback_source import PlaybackSource
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.suspension import PlaybackSuspension


def _turn_off(channel: ControlChannel) -> TurnOff:
    """Build the TurnOff the service posts on ``stop``."""
    return TurnOff(channel, ActiveContext(Path("/music")), IdlePlayback())


def _transport(channel: ControlChannel, player: Player) -> Transport:
    """Build the controls the service gives the loop."""
    context = ActiveContext(Path("/music"))
    return Transport(channel, context, player, PlaybackChoices())


def _playback(shelf: list[Part], *, repeat: bool = False) -> SelectionPlayback:
    """Return playback over one album whose finished parts are ``shelf``, live."""
    selection = Selection((GrowingShelf("album", shelf),))
    return SelectionPlayback(
        selection, settings=lambda: PlaybackSettings(repeat=repeat)
    )


async def _settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def _stop(*tasks: asyncio.Task[None]) -> None:
    """Cancel and reap the loop + writer tasks of a harness."""
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@final
class _Harness:
    """A running channel consumer + loop over a fake mpv player, torn down together."""

    __slots__ = (
        "_loop",
        "_serve",
        "channel",
        "health",
        "player",
        "sleeper",
        "suspension",
    )
    channel: ControlChannel
    player: FakePlayer
    health: PlaybackHealth
    sleeper: FakeSleeper
    suspension: PlaybackSuspension
    _serve: asyncio.Task[None]
    _loop: asyncio.Task[None]

    def __new__(cls, source: PlaybackSource) -> Self:
        self = super().__new__(cls)
        self.channel = ControlChannel(source)
        self.player = FakePlayer()
        self.health = PlaybackHealth()
        self.sleeper = FakeSleeper()
        transport = _transport(self.channel, self.player)
        self.suspension = transport.suspension
        loop = ProgramLoop(
            self.channel, self.player, self.sleeper, self.health, transport
        )
        self._serve = asyncio.create_task(self.channel.serve())
        self._loop = asyncio.create_task(loop.run())
        return self

    async def stop(self) -> None:
        await _stop(self._loop, self._serve)


@final
class _PausingPlayer:
    """A player whose ``play`` pauses the suspension while mpv answers the load."""

    __slots__ = ("_inner", "suspension")
    _inner: FakePlayer
    suspension: PlaybackSuspension | None

    def __new__(cls, inner: FakePlayer) -> Self:
        self = super().__new__(cls)
        self._inner = inner
        self.suspension = None
        return self

    async def await_ready(self) -> None:
        await self._inner.await_ready()

    async def play(self, part: Part, *, paused: bool, speed: float) -> FakePlayHandle:
        handle = await self._inner.play(part, paused=paused, speed=speed)
        if self.suspension is not None:
            self.suspension.pause()  # after the flag was passed, before play returns
        return handle

    def pause(self) -> None:
        self._inner.pause()

    def resume(self) -> None:
        self._inner.resume()

    def set_speed(self, speed: float) -> None:
        self._inner.set_speed(speed)

    def skip(self, seconds: int) -> bool:
        return self._inner.skip(seconds)

    def stop(self) -> None:
        self._inner.stop()


class TestTrackLoadIsLogged:
    async def test_each_load_logs_one_info_line_naming_album_and_part(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon.programs.loop"):
            harness = _Harness(_playback([Part("id001", 1)]))
            await harness.player.wait_for(1)
            await harness.stop()
        loaded = [r for r in caplog.records if "track loaded" in r.getMessage()]
        assert len(loaded) == 1
        assert loaded[0].levelno == logging.INFO
        assert "album" in loaded[0].getMessage()
        assert "id001" in loaded[0].getMessage()
        assert "paused=False" in loaded[0].getMessage()

    async def test_a_pause_during_the_load_does_not_change_the_logged_flag(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        inner = FakePlayer()
        player = _PausingPlayer(inner)
        channel = ControlChannel(_playback([Part("id001", 1)]))
        transport = _transport(channel, player)
        suspension = transport.suspension
        player.suspension = suspension
        loop = ProgramLoop(channel, player, FakeSleeper(), PlaybackHealth(), transport)
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon.programs.loop"):
            serve = asyncio.create_task(channel.serve())
            run = asyncio.create_task(loop.run())
            await inner.wait_for(1)
            await _settle()
            await _stop(run, serve)
        assert inner.paused_flags[0] is False  # the flag play() was given
        loaded = [
            r.getMessage() for r in caplog.records if "track loaded" in r.getMessage()
        ]
        assert "paused=False" in loaded[0]

    async def test_a_load_while_paused_says_paused(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon.programs.loop"):
            harness = _Harness(_playback([Part("id001", 1)]))
            await harness.player.wait_for(1)
            harness.suspension.pause()
            await _settle()
            # A buffered eof under pause reloads the same part, paused.
            harness.player.handles[0].finish(EndFileReason.EOF)
            await harness.player.wait_for(2)
            await _settle()
            await harness.stop()
        loaded = [
            r.getMessage() for r in caplog.records if "track loaded" in r.getMessage()
        ]
        assert len(loaded) == 2
        assert "paused=True" in loaded[1]


class TestAutoAdvance:
    async def test_part_end_advances_to_different_part(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]
        harness.player.handles[0].finish(EndFileReason.EOF)  # natural end -- no skip
        await harness.player.wait_for(2)
        assert harness.player.parts[1] != first  # auto-advanced to a different Part
        await harness.stop()

    async def test_full_pool_rotates_without_repeat(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.player.handles[0].finish(EndFileReason.EOF)
        await harness.player.wait_for(2)
        harness.player.handles[1].finish(EndFileReason.EOF)
        await harness.player.wait_for(3)
        assert harness.player.parts[0] != harness.player.parts[1]
        assert harness.player.parts[1] != harness.player.parts[2]
        await harness.stop()


class TestSingleTrackLoops:
    async def test_part_end_replays_sole_part_on_repeat(self) -> None:
        harness = _Harness(_playback([Part("id001", 1)], repeat=True))
        await harness.player.wait_for(1)
        harness.player.handles[0].finish(EndFileReason.EOF)
        await harness.player.wait_for(2)
        assert harness.player.parts[1] == harness.player.parts[0]  # looped the one Part
        await harness.stop()


class TestFinishedTracksJoinAtTheNextPick:
    """Playback reads the catalog when it picks; it never waits for creation."""

    async def test_a_track_finished_while_playing_is_picked_next(self) -> None:
        shelf = [Part("id001", 1)]
        harness = _Harness(_playback(shelf))
        await harness.player.wait_for(1)
        shelf.append(Part("id002", 2))  # a creation finishes track 2 meanwhile
        harness.player.handles[0].finish(EndFileReason.EOF)
        await harness.player.wait_for(2)
        assert harness.player.parts[1].index == 2
        await harness.stop()


class TestOffInterrupts:
    async def test_off_stops_the_player_and_idles(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.channel.post(_turn_off(harness.channel))  # interrupts
        await _settle()
        assert harness.player.stops >= 1  # mpv unloaded (stop), not advanced
        assert harness.channel.source.is_off
        await harness.stop()


class TestSkipInterrupts:
    async def test_skip_plays_next(self, rotating: SelectionPlayback) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]
        harness.channel.post(StepForward())  # a user next interrupts
        await harness.player.wait_for(2)
        assert harness.player.parts[1] != first  # loaded the advanced part
        await harness.stop()


class TestPauseResume:
    """Pause holds the current load in place (no reload); resume continues it."""

    async def test_pause_does_not_advance_and_resume_continues(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]

        harness.suspension.pause()  # click-free set_property pause; loop keeps awaiting
        await _settle()
        assert harness.suspension.is_paused
        assert harness.player.pauses == 1  # delegated to the player
        assert len(harness.player.parts) == 1  # NO reload -- the click-free hold

        harness.suspension.resume()
        await _settle()
        assert harness.player.resumes == 1
        assert (
            len(harness.player.parts) == 1
        )  # still no reload -- mpv continued in place

        harness.player.handles[0].finish(
            EndFileReason.EOF
        )  # the eof arrives after resume
        await harness.player.wait_for(2)
        assert harness.player.parts[1] != first  # advanced once resumed
        await harness.stop()

    async def test_next_while_paused_plays_new_part_paused(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]
        harness.suspension.pause()
        await _settle()

        harness.channel.post(StepForward())  # move the cursor while paused (interrupts)
        await harness.player.wait_for(2)
        assert harness.player.parts[1] != first  # played the newly-cursored part
        assert harness.player.paused_flags[1] is True  # loaded paused (Fork B / I6)
        await harness.stop()


class TestPreviousRestartsTheFirstPart:
    """Previous on the first part loads that part again, from its beginning."""

    async def test_it_loads_the_same_part_again(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.channel.post(StepBack())
        await _settle()
        assert [part.index for part in harness.player.parts] == [1, 1]
        assert harness.player.paused_flags[1] is False
        await harness.stop()

    async def test_a_paused_album_stays_paused(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.suspension.pause()
        harness.channel.post(StepBack())
        await _settle()
        assert [part.index for part in harness.player.parts] == [1, 1]
        assert harness.player.paused_flags[1] is True
        await harness.stop()

    async def test_the_restarted_part_still_advances_at_its_end(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.channel.post(StepBack())
        await harness.player.wait_for(2)
        harness.player.handles[1].finish(EndFileReason.EOF)
        await harness.player.wait_for(3)
        assert harness.player.parts[2].index != 1
        await harness.stop()


class TestAnEndBeforeARestartDoesNotAdvance:
    """An end seen before the part was started again must not move the cursor.

    The part is the same on both sides of a restart, so comparing parts cannot
    tell the old end from a new one. Each test forces the order: the restart is
    first in the queue, and the loop posts its advance behind it.
    """

    @staticmethod
    async def _end_behind(source: SelectionPlayback, *, switch: bool) -> list[int]:
        """Queue a restart, end the part, then apply both; return what loaded."""
        channel = ControlChannel(source)
        player = FakePlayer()
        loop = ProgramLoop(
            channel,
            player,
            FakeSleeper(),
            PlaybackHealth(),
            _transport(channel, player),
        )
        run = asyncio.create_task(loop.run())
        await player.wait_for(1)
        if switch:
            again = SelectionPlayback(source.selection)
            active = ActiveSelection(source.selection, "radio")
            channel.post(
                SwitchSelection(channel, ActiveContext(Path("/music")), again, active)
            )
        else:
            channel.post(StepBack())
        player.handles[0].finish(EndFileReason.EOF)
        await _settle()  # no writer yet: the loop has seen the end and posted
        serve = asyncio.create_task(channel.serve())
        await _settle()
        await _stop(run, serve)
        return [part.index for part in player.parts]

    async def test_previous_on_the_first_part(
        self, rotating: SelectionPlayback
    ) -> None:
        assert await self._end_behind(rotating, switch=False) == [1, 1]

    async def test_playing_the_album_that_is_already_playing(
        self, rotating: SelectionPlayback
    ) -> None:
        assert await self._end_behind(rotating, switch=True) == [1, 1]

    async def test_a_restart_during_the_backoff_of_a_bad_file(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        player = FakePlayer()
        sleeper = _GateSleeper()
        loop = ProgramLoop(
            channel, player, sleeper, PlaybackHealth(), _transport(channel, player)
        )
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())
        await player.wait_for(1)
        player.handles[0].finish(EndFileReason.ERROR)
        await _settle()
        assert sleeper.sleeps  # the end is seen; its advance is not posted yet
        channel.post(StepBack())
        await _settle()
        sleeper.release()
        await _settle()
        assert [part.index for part in player.parts] == [1, 1]
        await _stop(run, serve)


class TestAPauseBeforeThePostedAdvance:
    """A pause applied before the writer reaches the Rotate drops the advance.

    The writer is started only after the pause, so the loop has already seen the
    part end while playing and posted its advance.
    """

    @staticmethod
    @contextlib.asynccontextmanager
    async def _paused_behind_the_advance(
        source: SelectionPlayback, reason: EndFileReason
    ) -> AsyncGenerator[tuple[FakePlayer, PlaybackSuspension, PlaybackHealth]]:
        channel = ControlChannel(source)
        player = FakePlayer()
        health = PlaybackHealth()
        transport = _transport(channel, player)
        suspension = transport.suspension
        loop = ProgramLoop(channel, player, FakeSleeper(), health, transport)
        run = asyncio.create_task(loop.run())
        await player.wait_for(1)
        player.handles[0].finish(reason)
        await _settle()  # no writer yet: the advance is posted, not applied
        suspension.pause()
        serve = asyncio.create_task(channel.serve())
        await _settle()
        yield player, suspension, health
        await _stop(run, serve)

    async def test_a_clean_end_reloads_the_part_paused_once(
        self, rotating: SelectionPlayback
    ) -> None:
        async with self._paused_behind_the_advance(rotating, EndFileReason.EOF) as (
            player,
            _,
            _,
        ):
            assert [part.index for part in player.parts] == [1, 1]
            assert player.paused_flags == [False, True]

    async def test_a_clean_end_still_advances_after_the_resume(
        self, rotating: SelectionPlayback
    ) -> None:
        async with self._paused_behind_the_advance(rotating, EndFileReason.EOF) as (
            player,
            suspension,
            _,
        ):
            suspension.resume()
            player.handles[-1].finish(EndFileReason.EOF)
            await _settle()
            assert player.parts[-1].index != 1

    async def test_a_bad_file_is_held_with_its_fault(
        self, rotating: SelectionPlayback
    ) -> None:
        async with self._paused_behind_the_advance(rotating, EndFileReason.ERROR) as (
            player,
            _,
            health,
        ):
            assert (rotating.position, len(player.parts)) == (1, 1)
            assert health.fault_for(rotating.playing) is not None

    async def test_a_held_bad_file_is_left_on_resume(
        self, rotating: SelectionPlayback
    ) -> None:
        async with self._paused_behind_the_advance(rotating, EndFileReason.ERROR) as (
            player,
            suspension,
            _,
        ):
            suspension.resume()
            await _settle()
            assert len(player.parts) == 2
            assert player.parts[1].index != 1


class TestPausedEofGuard:
    """Z T3: an eof buffered just before a pause must not advance the cursor."""

    async def test_eof_under_pause_reloads_current_paused(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]

        harness.suspension.pause()
        await _settle()
        # An eof mpv buffered in the instant before the pause resolves the load.
        harness.player.handles[0].finish(EndFileReason.EOF)
        await harness.player.wait_for(2)

        assert (
            harness.player.parts[1] == first
        )  # T3: did NOT advance -- current reloaded
        assert harness.player.paused_flags[1] is True  # reloaded paused (I6)
        await harness.stop()


class TestCrashRecovery:
    """A crash replays the current part after WaitReady, honouring pause (I6/I7)."""

    async def test_crash_mid_playback_replays_current(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]

        harness.player.become_not_ready()  # the reconnect gap after the crash
        harness.player.handles[0].crash()  # socket EOF -> synthetic ``crashed`` (I7)
        await _settle()
        assert len(harness.player.parts) == 1  # parked in WaitReady -- no advance

        harness.player.become_ready()  # mpv reconnected
        await harness.player.wait_for(2)
        assert harness.player.parts[1] == first  # replayed the CURRENT part (I6)
        assert harness.player.paused_flags[1] is False  # not paused -> plays
        await harness.stop()

    async def test_crash_while_paused_replays_paused(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        first = harness.player.parts[0]

        harness.suspension.pause()
        await _settle()
        harness.player.become_not_ready()
        harness.player.handles[0].crash()
        await _settle()

        harness.player.become_ready()
        await harness.player.wait_for(2)
        assert harness.player.parts[1] == first  # cursor unmoved (I6)
        assert harness.player.paused_flags[1] is True  # reload honours pause (I6)
        await harness.stop()


@final
class _GateSleeper:
    """A Sleeper whose ``sleep`` blocks until released -- pins the backoff window."""

    __slots__ = ("_gate", "sleeps")
    _gate: asyncio.Event
    sleeps: list[float]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._gate = asyncio.Event()
        self.sleeps = []
        return self

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await self._gate.wait()

    def release(self) -> None:
        self._gate.set()


class TestLoadFailure:
    """A load mpv will not accept is observable and bounded, never a hot spin."""

    async def test_load_failure_is_observable_and_backs_off(
        self, rotating: SelectionPlayback, caplog: pytest.LogCaptureFixture
    ) -> None:
        channel = ControlChannel(rotating)
        player = FakePlayer()
        player.fail_next_load(ConnectionError("mpv is not ready"))
        health = PlaybackHealth()
        sleeper = _GateSleeper()
        transport = _transport(channel, player)
        loop = ProgramLoop(channel, player, sleeper, health, transport)
        serve = asyncio.create_task(channel.serve())
        with caplog.at_level(logging.ERROR):
            run = asyncio.create_task(loop.run())
            for _ in range(500):
                if health.fault is not None and sleeper.sleeps:
                    break
                await asyncio.sleep(0)

            fault = health.fault
            assert fault is not None  # observable via status, not swallowed
            assert fault.kind is PlaybackFaultKind.PLAYER_UNAVAILABLE
            assert sleeper.sleeps  # backed off rather than spinning hot

            sleeper.release()  # let the loop retry; the next load succeeds
            await player.wait_for(1)
            assert player.parts  # recovered and loaded after the failed load
        await _stop(run, serve)

    async def test_a_failed_load_unloads_the_part_before_it(
        self, rotating: SelectionPlayback
    ) -> None:
        # mpv may still hold the old part, which a resume would sound under the
        # new part's name.
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.suspension.pause()
        harness.player.fail_next_load(ConnectionError("Permission denied"))
        harness.channel.post(StepForward())
        await harness.player.wait_for(2)
        assert harness.player.stops == 1
        await harness.stop()

    async def test_rejected_loadfile_surfaces_player_unavailable(
        self, rotating: SelectionPlayback
    ) -> None:
        # A command-level loadfile rejection reaches the loop as ConnectionError
        # (raised by MpvProgramPlayer.play); the loop must surface it on the
        # health fault, not park silently on a never-resolving ended-future.
        channel = ControlChannel(rotating)
        player = FakePlayer()
        player.fail_next_load(ConnectionError("mpv rejected loadfile: unknown command"))
        health = PlaybackHealth()
        sleeper = _GateSleeper()
        loop = ProgramLoop(
            channel, player, sleeper, health, _transport(channel, player)
        )
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())
        for _ in range(500):
            if health.fault is not None and sleeper.sleeps:
                break
            await asyncio.sleep(0)

        fault = health.fault
        assert fault is not None  # observable via status, not a silent wedge
        assert fault.kind is PlaybackFaultKind.PLAYER_UNAVAILABLE
        assert "mpv rejected loadfile" in fault.reason
        await _stop(run, serve)


class TestErrorReasonAdvances:
    """A bad-file ``error`` reason records a per-part fault, then advances past it."""

    async def test_error_records_a_fault_and_advances(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        player = FakePlayer()
        health = PlaybackHealth()
        sleeper = _GateSleeper()
        transport = _transport(channel, player)
        loop = ProgramLoop(channel, player, sleeper, health, transport)
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())

        await player.wait_for(1)
        first = player.parts[0]
        player.handles[0].finish(EndFileReason.ERROR)  # mpv could not play the file
        for _ in range(500):
            if health.fault is not None and sleeper.sleeps:
                break
            await asyncio.sleep(0)

        fault = health.fault
        assert fault is not None
        assert fault.kind is PlaybackFaultKind.TRACK_ERROR
        assert fault.part_index == first.index

        sleeper.release()  # let the loop advance past the bad part
        await player.wait_for(2)
        assert player.parts[1] != first  # skipped forward
        await _stop(run, serve)


class TestContainmentRefusalAdvances:
    """A part the player refuses before loadfile (containment) is skipped, not spun."""

    async def test_refused_part_records_a_fault_and_advances(
        self, rotating: SelectionPlayback
    ) -> None:
        # A hostile/corrupt manifest part path (symlink or escaping the album dir)
        # makes the player raise ValueError from its containment gate before
        # loadfile. The loop must treat it like a bad file: record a per-part
        # TRACK_ERROR and advance past it -- never hot-spin on the ValueError.
        channel = ControlChannel(rotating)
        player = FakePlayer()
        player.fail_next_load(ValueError("part name escapes its root"))
        health = PlaybackHealth()
        sleeper = _GateSleeper()
        transport = _transport(channel, player)
        loop = ProgramLoop(channel, player, sleeper, health, transport)
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())

        for _ in range(500):
            if health.fault is not None and sleeper.sleeps:
                break
            await asyncio.sleep(0)

        fault = health.fault
        assert fault is not None  # observable, not a silent hot spin
        assert fault.kind is PlaybackFaultKind.TRACK_ERROR

        sleeper.release()  # let the loop advance past the refused part
        await player.wait_for(1)
        assert player.parts  # advanced to (and loaded) a following part
        await _stop(run, serve)


class TestPausedFaultHolds:
    """A part that cannot play is not skipped while paused: the user decides.

    The fault is recorded, the cursor holds and the file is not loaded again.
    Resuming skips the part, and a step or a switch leaves it.
    """

    @staticmethod
    async def _held_on_a_refused_part(source: PlaybackSource) -> _Harness:
        """Pause, then press Next onto a part the player refuses to load."""
        harness = _Harness(source)
        await harness.player.wait_for(1)
        harness.suspension.pause()
        harness.player.fail_next_load(ValueError("part name escapes its root"))
        harness.channel.post(StepForward())
        await _settle()
        return harness

    async def test_a_refused_part_holds_the_cursor(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = await self._held_on_a_refused_part(rotating)
        assert rotating.position == 2  # the part Next chose, and no further
        assert len(harness.player.parts) == 1  # and no reload while it holds
        await harness.stop()

    async def test_the_fault_stands_while_the_cursor_holds(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = await self._held_on_a_refused_part(rotating)
        fault = harness.health.fault
        assert fault is not None
        assert (fault.part_index, fault.kind) == (2, PlaybackFaultKind.TRACK_ERROR)
        await harness.stop()

    async def test_the_fault_says_why_the_part_was_refused(
        self, rotating: SelectionPlayback, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.programs.loop"):
            harness = await self._held_on_a_refused_part(rotating)
        fault = harness.health.fault
        assert fault is not None
        assert fault.reason == "part name escapes its root"
        assert [r.getMessage() for r in caplog.records] == [
            "'album/id002' cannot be played: part name escapes its root"
        ]
        assert caplog.records[0].exc_info is not None  # the raw cause, for the log
        await harness.stop()

    async def test_a_refused_part_unloads_the_one_before_it(
        self, rotating: SelectionPlayback
    ) -> None:
        # The refusal comes before ``loadfile``, so mpv still holds the old part
        # and a resume would sound it.
        harness = await self._held_on_a_refused_part(rotating)
        assert harness.player.stops == 1
        await harness.stop()

    async def test_resume_skips_the_refused_part(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = await self._held_on_a_refused_part(rotating)
        harness.suspension.resume()
        await harness.player.wait_for(2)
        assert harness.player.parts[1].index != 2
        assert harness.player.paused_flags[1] is False
        await harness.stop()

    async def test_a_step_leaves_the_refused_part(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = await self._held_on_a_refused_part(rotating)
        harness.channel.post(StepForward())
        await harness.player.wait_for(2)
        await _settle()
        assert [part.index for part in harness.player.parts] == [1, 3]
        assert harness.player.paused_flags[1] is True  # still paused
        await harness.stop()

    async def test_stop_leaves_the_refused_part(
        self, rotating: SelectionPlayback
    ) -> None:
        harness = await self._held_on_a_refused_part(rotating)
        harness.suspension.reset()
        harness.channel.post(_turn_off(harness.channel))
        await _settle()
        assert harness.channel.source.is_off
        assert len(harness.player.parts) == 1
        await harness.stop()

    async def test_a_bad_file_under_pause_holds_without_reloading(
        self, rotating: SelectionPlayback
    ) -> None:
        # mpv accepts the load and reports the bad file afterwards.
        harness = _Harness(rotating)
        await harness.player.wait_for(1)
        harness.suspension.pause()
        harness.player.handles[0].finish(EndFileReason.ERROR)
        await _settle()
        assert (rotating.position, len(harness.player.parts)) == (1, 1)
        fault = harness.health.fault
        assert fault is not None
        assert fault.kind is PlaybackFaultKind.TRACK_ERROR
        await harness.stop()

    async def test_a_pause_during_the_backoff_holds_the_cursor(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        player = FakePlayer()
        sleeper = _GateSleeper()
        transport = _transport(channel, player)
        suspension = transport.suspension
        loop = ProgramLoop(channel, player, sleeper, PlaybackHealth(), transport)
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())
        await player.wait_for(1)
        player.handles[0].finish(EndFileReason.ERROR)
        await _settle()
        assert sleeper.sleeps  # backing off, not paused yet

        suspension.pause()
        sleeper.release()
        await _settle()
        assert (rotating.position, len(player.parts)) == (1, 1)
        await _stop(run, serve)


class TestLoopSurvivesAFailingStep:
    """The run() guard keeps playback alive when one step raises unexpectedly."""

    async def test_run_survives_and_plays_after_a_failing_step(
        self, rotating: SelectionPlayback, caplog: pytest.LogCaptureFixture
    ) -> None:
        channel = ControlChannel(rotating)
        player = FakePlayer()
        player.fail_next_load(RuntimeError("boom"))  # an unexpected error, not IO
        loop = ProgramLoop(
            channel,
            player,
            FakeSleeper(),
            PlaybackHealth(),
            _transport(channel, player),
        )
        serve = asyncio.create_task(channel.serve())
        run = asyncio.create_task(loop.run())
        with caplog.at_level(logging.ERROR):
            for _ in range(500):
                if player.parts:
                    break
                await asyncio.sleep(0)
        await _stop(run, serve)
        assert player.parts  # the loop recovered and played after the crash
        assert any(
            "unexpected error in a step" in r.getMessage() for r in caplog.records
        )

"""Tests for punt_vox.daemon.playback -- PlaybackQueue and audio helpers."""
# pyright: reportPrivateUsage=false, reportMissingImports=false, reportCallIssue=false, reportAttributeAccessIssue=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from conftest import _get_valid_mp3_bytes  # pyright: ignore[reportPrivateUsage]

from punt_vox.daemon import audio_context
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.playback import (
    _PLAYBACK_TIMEOUT_DEFAULT_S,
    PlaybackItem,
    PlaybackQueue,
)
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from collections.abc import Iterator


def _make_playback_queue() -> PlaybackQueue:
    """Build a fresh PlaybackQueue for testing."""
    return PlaybackQueue(SystemPlaybackHost())


class TestConsumerResilience:
    """A raising item must not hang its client or wedge the queue for later items."""

    def test_raising_item_resolves_failure_and_queue_survives(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bad = tmp_path / "bad.mp3"
        good = tmp_path / "good.mp3"

        async def fake_play(self: PlaybackQueue, path: Path, **_kw: object) -> None:
            if path.name == "bad.mp3":
                raise RuntimeError("boom")
            # A clean, real-duration success for the following item.
            self.record(PlaybackResult(path, 0, 1.0, ""))

        monkeypatch.setattr(PlaybackQueue, "play_audio", fake_play)

        async def _run() -> tuple[PlaybackResult, PlaybackResult]:
            pq = PlaybackQueue(SystemPlaybackHost())
            consumer = asyncio.create_task(pq.consumer())
            loop = asyncio.get_running_loop()
            fut_bad: asyncio.Future[PlaybackResult] = loop.create_future()
            fut_good: asyncio.Future[PlaybackResult] = loop.create_future()
            await pq.enqueue(
                PlaybackItem(
                    path=bad,
                    request_id="1",
                    notify=asyncio.Event(),
                    admission=CallLine().admit(),
                    outcome=fut_bad,
                )
            )
            await pq.enqueue(
                PlaybackItem(
                    path=good,
                    request_id="2",
                    notify=asyncio.Event(),
                    admission=CallLine().admit(),
                    outcome=fut_good,
                )
            )
            try:
                r_bad = await asyncio.wait_for(fut_bad, timeout=2)
                r_good = await asyncio.wait_for(fut_good, timeout=2)
            finally:
                consumer.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await consumer
            return r_bad, r_good

        r_bad, r_good = asyncio.run(_run())

        # The crashing item resolved to a failure -- the client gets an error,
        # not a 600s hang.
        assert r_bad.rc == -1
        assert not r_bad.ok
        # The queue is not wedged: the next item still played and succeeded.
        assert r_good.ok

    def test_cancel_mid_item_resolves_outcome_no_hang(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancelling the consumer mid-item still resolves the item's outcome.

        PlayHandler awaits the outcome future with no timeout, so a pending
        future on daemon shutdown (task cancellation) would hang the request
        forever and leak the task.
        """
        started = asyncio.Event()
        active = tmp_path / "active.mp3"
        pending = tmp_path / "pending.mp3"
        active.write_bytes(b"speech")
        pending.touch()
        active_at_reap: list[bool] = []

        async def blocked_player() -> tuple[bytes, bytes]:
            started.set()
            await asyncio.Event().wait()  # never completes -> cancelled here
            return b"", b""

        async def wait_for_killed_player() -> int:
            active_at_reap.append(active.exists())
            return -9

        proc = MagicMock()
        proc.communicate = AsyncMock(side_effect=blocked_player)
        proc.wait = AsyncMock(side_effect=wait_for_killed_player)
        monkeypatch.setattr(
            asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
        )
        monkeypatch.setattr(
            PlaybackQueue, "_compute_timeout", AsyncMock(return_value=1.0)
        )

        async def _run() -> PlaybackResult:
            pq = PlaybackQueue(SystemPlaybackHost())
            consumer = asyncio.create_task(pq.consumer())
            loop = asyncio.get_running_loop()
            outcome: asyncio.Future[PlaybackResult] = loop.create_future()
            await pq.enqueue(
                PlaybackItem(
                    path=active,
                    request_id="1",
                    notify=asyncio.Event(),
                    admission=CallLine().admit(),
                    outcome=outcome,
                    discard=active.unlink,
                )
            )
            await started.wait()  # consumer is inside play_audio, holding the item
            pending_done = asyncio.Event()
            await pq.enqueue(
                PlaybackItem(
                    path=pending,
                    request_id="2",
                    notify=pending_done,
                    admission=CallLine().admit(),
                    discard=pending.unlink,
                )
            )
            consumer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await consumer
            assert pending_done.is_set()
            assert not pending.exists()
            assert not active.exists()
            # The finally must have resolved the outcome despite the cancel.
            return await asyncio.wait_for(outcome, timeout=2)

        result = asyncio.run(_run())

        assert result.rc == -1
        assert not result.ok
        assert "interrupted" in result.stderr
        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()
        assert active_at_reap == [True]


def _fake_proc(rc: int, stderr: bytes) -> MagicMock:
    """Build a fake asyncio subprocess returning (rc, stderr)."""
    proc = MagicMock()
    proc.returncode = rc
    proc.communicate = AsyncMock(return_value=(b"", stderr))
    proc.wait = AsyncMock(return_value=rc)
    proc.kill = MagicMock()
    return proc


class TestPlayAudioObservability:
    """``PlaybackQueue.play_audio`` must never silently discard playback failures."""

    async def test_timeout_reaps_player_and_records_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        audio = tmp_path / "timed-out.mp3"
        audio.write_bytes(b"audio")
        playback = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"")
        proc.communicate = AsyncMock(side_effect=TimeoutError)
        proc.wait = AsyncMock()
        monkeypatch.setattr(
            PlaybackQueue, "_compute_timeout", AsyncMock(return_value=1)
        )
        monkeypatch.setattr(
            asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
        )

        await playback.play_audio(audio)

        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()
        result = playback.last_result
        assert result is not None
        assert result.rc == -1
        assert result.stderr == "timeout after 1.0s"

    def test_nonzero_exit_logs_error_and_records(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=1, stderr=b"some stderr")

        with (
            caplog.at_level(logging.ERROR, logger="punt_vox.daemon"),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert "FAILED" in caplog.text
        assert "some stderr" in caplog.text
        assert pq.last_result is not None
        assert pq.last_result.rc == 1
        assert pq.last_result.stderr == "some stderr"

    def test_suspiciously_fast_success_logs_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"")

        ticks = iter([100.0, 100.001])

        with (
            caplog.at_level(logging.WARNING, logger="punt_vox.daemon"),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
            patch(
                "punt_vox.daemon.playback._monotonic",
                side_effect=lambda: next(ticks),
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert "SUSPICIOUS" in caplog.text
        assert pq.last_result is not None
        assert pq.last_result.rc == 0

    def test_binary_missing_logs_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()

        with (
            caplog.at_level(logging.ERROR, logger="punt_vox.daemon"),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(side_effect=FileNotFoundError("no binary")),
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert "FAILED" in caplog.text
        assert "not found" in caplog.text
        assert pq.last_result is not None
        assert pq.last_result.rc == -1
        assert "FileNotFoundError" in pq.last_result.stderr

    def test_zero_byte_file_logs_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        audio = tmp_path / "empty.mp3"
        audio.write_bytes(b"")
        pq = _make_playback_queue()

        with caplog.at_level(logging.ERROR, logger="punt_vox.daemon"):
            asyncio.run(pq.play_audio(audio))

        assert "0-byte" in caplog.text
        assert pq.last_result is not None
        assert pq.last_result.rc == -1

    def test_last_playback_updated_on_success(self, tmp_path: Path) -> None:
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"Stream #0:0 mp3, 44100 Hz")

        ticks = iter([100.0, 100.5])

        with (
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
            patch(
                "punt_vox.daemon.playback._monotonic",
                side_effect=lambda: next(ticks),
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert pq.last_result is not None
        assert pq.last_result.rc == 0
        assert pq.last_result.elapsed_s == 0.5
        assert pq.last_result.path == audio


class TestProbeDuration:
    """``audio_duration`` extracts audio duration via ffprobe."""

    def test_returns_duration_for_valid_audio(self, tmp_path: Path) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        audio = tmp_path / "silence.mp3"
        audio.write_bytes(_get_valid_mp3_bytes())
        duration = asyncio.run(audio_duration(audio))
        assert duration is not None
        assert duration > 0.0

    def test_returns_none_for_missing_file(self, tmp_path: Path) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        missing = tmp_path / "nonexistent.mp3"
        duration = asyncio.run(audio_duration(missing))
        assert duration is None

    def test_returns_none_for_bad_format(self, tmp_path: Path) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        bad = tmp_path / "garbage.mp3"
        bad.write_bytes(b"not audio data at all")
        duration = asyncio.run(audio_duration(bad))
        # ffprobe may return None or an error; either way, no crash
        assert duration is None or isinstance(duration, float)

    def test_returns_none_when_ffprobe_missing(self, tmp_path: Path) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        audio = tmp_path / "silence.mp3"
        audio.write_bytes(_get_valid_mp3_bytes())
        with patch(
            "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
            AsyncMock(side_effect=FileNotFoundError("ffprobe")),
        ):
            duration = asyncio.run(audio_duration(audio))
        assert duration is None

    def test_returns_none_on_timeout(self, tmp_path: Path) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        audio = tmp_path / "silence.mp3"
        audio.write_bytes(_get_valid_mp3_bytes())
        proc = MagicMock()
        proc.communicate = AsyncMock(side_effect=TimeoutError)
        with patch(
            "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ):
            duration = asyncio.run(audio_duration(audio))
        assert duration is None

    def test_logs_duration_at_debug(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        from punt_vox.daemon.audio_context import audio_duration

        audio = tmp_path / "silence.mp3"
        audio.write_bytes(_get_valid_mp3_bytes())
        with caplog.at_level(logging.DEBUG, logger="punt_vox.daemon"):
            duration = asyncio.run(audio_duration(audio))
        if duration is not None:
            assert "Probed duration" in caplog.text


class TestPlayAudioProportionalTimeout:
    """``PlaybackQueue.play_audio`` uses probed duration for its timeout."""

    def test_uses_probed_duration_for_timeout(self, tmp_path: Path) -> None:
        """A 150s file gets timeout = max(150+10, 120) = 160s."""
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"")
        ticks = iter([100.0, 100.5])

        captured_timeout: list[float] = []
        original_wait_for = asyncio.wait_for

        async def spy_wait_for(coro: object, *, timeout: float) -> object:
            captured_timeout.append(timeout)
            return await original_wait_for(coro, timeout=timeout)  # type: ignore[arg-type]

        with (
            patch(
                "punt_vox.daemon.system_playback_host.audio_duration",
                AsyncMock(return_value=150.0),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
            patch(
                "punt_vox.daemon.playback._monotonic",
                side_effect=lambda: next(ticks),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.wait_for",
                side_effect=spy_wait_for,
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert len(captured_timeout) == 1
        assert captured_timeout[0] == pytest.approx(160.0, abs=0.1)  # pyright: ignore[reportUnknownMemberType]

    def test_falls_back_to_default_when_probe_fails(self, tmp_path: Path) -> None:
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"")
        ticks = iter([100.0, 100.5])

        captured_timeout: list[float] = []
        original_wait_for = asyncio.wait_for

        async def spy_wait_for(coro: object, *, timeout: float) -> object:
            captured_timeout.append(timeout)
            return await original_wait_for(coro, timeout=timeout)  # type: ignore[arg-type]

        with (
            patch(
                "punt_vox.daemon.system_playback_host.audio_duration",
                AsyncMock(return_value=None),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
            patch(
                "punt_vox.daemon.playback._monotonic",
                side_effect=lambda: next(ticks),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.wait_for",
                side_effect=spy_wait_for,
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert len(captured_timeout) == 1
        assert captured_timeout[0] == _PLAYBACK_TIMEOUT_DEFAULT_S

    def test_short_duration_uses_default_minimum(self, tmp_path: Path) -> None:
        """A 5s file gets timeout = max(5+10, 120) = 120s (default wins)."""
        audio = tmp_path / "out.mp3"
        audio.write_bytes(b"\xff\xfbfake mp3 body")
        pq = _make_playback_queue()
        proc = _fake_proc(rc=0, stderr=b"")
        ticks = iter([100.0, 100.5])

        captured_timeout: list[float] = []
        original_wait_for = asyncio.wait_for

        async def spy_wait_for(coro: object, *, timeout: float) -> object:
            captured_timeout.append(timeout)
            return await original_wait_for(coro, timeout=timeout)  # type: ignore[arg-type]

        with (
            patch(
                "punt_vox.daemon.system_playback_host.audio_duration",
                AsyncMock(return_value=5.0),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ),
            patch(
                "punt_vox.daemon.playback._monotonic",
                side_effect=lambda: next(ticks),
            ),
            patch(
                "punt_vox.daemon.playback.asyncio.wait_for",
                side_effect=spy_wait_for,
            ),
        ):
            asyncio.run(pq.play_audio(audio))

        assert len(captured_timeout) == 1
        assert captured_timeout[0] == _PLAYBACK_TIMEOUT_DEFAULT_S


class TestPlayerCommandVolume:
    """The notification/speech tier plays at a fixed sub-100% volume so that
    music (mpv, a separate process) is not drowned out -- the voice half of the
    two-tier static rebalance."""

    def test_afplay_carries_the_voice_volume_flag(self) -> None:
        from punt_vox.daemon.audio_context import player_command

        with patch("punt_vox.daemon.audio_context._is_darwin", return_value=True):
            cmd = player_command(Path("/scratch/clip.mp3"))

        assert cmd == ["afplay", "-v", "0.8", "/scratch/clip.mp3"]

    def test_ffplay_carries_the_voice_volume_flag(self) -> None:
        from punt_vox.daemon.audio_context import player_command

        with patch("punt_vox.daemon.audio_context._is_darwin", return_value=False):
            cmd = player_command(Path("/scratch/clip.mp3"))

        assert cmd == [
            "ffplay",
            "-nodisp",
            "-autoexit",
            "-volume",
            "80",
            "/scratch/clip.mp3",
        ]


class TestAudioContext:
    """The per-playback diagnostic snapshot must record facts that DIAGNOSE.

    The old snapshot logged five Linux audio-socket env vars on every
    playback -- on macOS all five were ``<unset>`` and told the operator
    nothing about the actual failure (72 playbacks in one session recorded
    the useless dict).  The macOS snapshot now records launchd manager
    name, ppid, and sid, which reveal whether the process is in the Aqua
    session where CoreAudio access is granted.
    """

    @pytest.fixture(autouse=True)
    def _forget_the_manager(self) -> Iterator[None]:
        """Drop the per-process manager answer before and after each test."""
        audio_context._launchctl_manager.cache_clear()
        yield
        audio_context._launchctl_manager.cache_clear()

    @staticmethod
    def _on_macos(
        monkeypatch: pytest.MonkeyPatch, *answers: str | Exception
    ) -> list[list[str]]:
        """Pretend to be macOS; launchctl gives *answers* in turn. Return its calls."""
        calls: list[list[str]] = []
        pending = iter(answers)

        def run(argv: list[str], **_kwargs: object) -> SimpleNamespace:
            calls.append(argv)
            answer = next(pending)
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(stdout=answer)

        monkeypatch.setattr(audio_context, "_is_darwin", lambda: True)
        monkeypatch.setattr(subprocess, "run", run)
        return calls

    def test_macos_snapshot_records_session_facts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only the macOS facts: none of the Linux audio-backend keys."""
        calls = self._on_macos(monkeypatch, "Aqua\n")

        assert audio_context.audio_snapshot() == {
            "mgr": "Aqua",
            "ppid": str(os.getppid()),
            "sid": str(os.getsid(0)),
        }
        assert calls == [["/bin/launchctl", "managername"]]

    def test_macos_snapshot_records_unhealthy_manager(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A Background/System manager is the operator-visible failure signal."""
        self._on_macos(monkeypatch, "Background\n")

        assert audio_context.audio_snapshot()["mgr"] == "Background"

    def test_linux_snapshot_still_captures_audio_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Linux keeps the audio-socket env vars ffplay needs."""
        monkeypatch.setattr(audio_context, "_is_darwin", lambda: False)
        monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
        monkeypatch.setenv("PULSE_SERVER", "unix:/run/user/1000/pulse/native")
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
        snap = audio_context.audio_snapshot()

        assert snap["XDG_RUNTIME_DIR"] == "/run/user/1000"
        assert snap["PULSE_SERVER"] == "unix:/run/user/1000/pulse/native"
        assert snap["DBUS_SESSION_BUS_ADDRESS"] == "<unset>"
        # And the macOS-only keys must not leak into the Linux snapshot.
        assert "mgr" not in snap
        assert "ppid" not in snap

    def test_launchctl_probe_caches_result_across_calls(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The manager cannot change without re-bootstrap; probe once, cache."""
        calls = self._on_macos(monkeypatch, "Aqua\n")

        managers = [audio_context.audio_snapshot()["mgr"] for _ in range(3)]

        assert managers == ["Aqua"] * 3
        assert len(calls) == 1

    @pytest.mark.parametrize(
        "failure",
        [
            FileNotFoundError("no launchctl"),
            subprocess.TimeoutExpired("launchctl", 2.0),
            "\n",
        ],
    )
    def test_a_failed_probe_reads_unknown_and_is_asked_again(
        self, monkeypatch: pytest.MonkeyPatch, failure: str | Exception
    ) -> None:
        """A missing, hung or silent launchctl never raises and never sticks.

        Caching ``"unknown"`` would conflate "I asked and the manager is X" with
        "I could not ask": one transient launchctl hiccup would blind the
        diagnostic for the daemon's lifetime. The next good answer supersedes
        the failure, and that one is cached.
        """
        calls = self._on_macos(monkeypatch, failure, "Aqua\n")

        managers = [audio_context.audio_snapshot()["mgr"] for _ in range(3)]

        assert managers == ["unknown", "Aqua", "Aqua"]
        assert len(calls) == 2

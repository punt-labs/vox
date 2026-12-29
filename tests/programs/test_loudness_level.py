"""Tests for TrackLoudness and LoudnessTarget: a track's loudness and its gain."""

from __future__ import annotations

import asyncio
import math
import os
import sys
from typing import TYPE_CHECKING

import pytest
from levels import meter
from pydub.generators import Sine

from punt_vox.daemon._audio import AudioSegment
from punt_vox.daemon.programs.loudness_level import LoudnessTarget, TrackLoudness

if TYPE_CHECKING:
    from pathlib import Path

_REPORT = """[Parsed_loudnorm_0 @ 0x1]
{
\t"input_i" : "-23.40",
\t"input_tp" : "-4.10",
\t"input_lra" : "1.20"
}
"""


def _hanging_ffmpeg(directory: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put an ``ffmpeg`` first on PATH that never finishes; return its PID file."""
    directory.mkdir()
    pid_file = directory / "ffmpeg.pid"
    fake = directory / "ffmpeg"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")
    return pid_file


async def _pid(pid_file: Path) -> int:
    async with asyncio.timeout(30):
        while not pid_file.exists() or not pid_file.read_text():
            await asyncio.sleep(0.01)
    return int(pid_file.read_text())


def _reaped(pid: int) -> bool:
    """True once ``pid`` is gone: killed and waited for, not a running process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _tone(path: Path, volume_dbfs: float) -> Path:
    tone = Sine(440).to_audio_segment(duration=4000, volume=volume_dbfs)
    tone.export(str(path), format="mp3", bitrate="128k")
    return path


class TestTrackLoudness:
    def test_reads_loudness_and_peak_from_the_loudnorm_report(self) -> None:
        loudness = TrackLoudness.from_report(_REPORT)

        assert loudness == TrackLoudness(-23.4, -4.1)

    def test_a_missing_report_is_refused(self) -> None:
        with pytest.raises(ValueError, match="no loudnorm report"):
            TrackLoudness.from_report("ffmpeg: some error\n")

    def test_a_report_without_loudness_is_refused(self) -> None:
        with pytest.raises(ValueError, match="no input_i"):
            TrackLoudness.from_report('{"input_tp": "-1.0"}')

    def test_a_report_with_a_non_number_is_refused(self) -> None:
        with pytest.raises(ValueError, match="input_i"):
            TrackLoudness.from_report('{"input_i": [], "input_tp": "-1.0"}')

    async def test_measures_a_real_track_as_the_levels_check_does(
        self, tmp_path: Path
    ) -> None:
        track = _tone(tmp_path / "t.mp3", -20.0)

        measured = (await TrackLoudness.measure(track)).integrated_lufs

        assert measured == pytest.approx(meter.loudness(track).integrated_lufs, abs=0.5)

    async def test_a_cancelled_measurement_reaps_ffmpeg(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pid_file = _hanging_ffmpeg(tmp_path / "bin", monkeypatch)
        task = asyncio.create_task(TrackLoudness.measure(tmp_path / "t.mp3"))
        pid = await _pid(pid_file)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert _reaped(pid)

    async def test_a_timed_out_measurement_reaps_ffmpeg(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pid_file = _hanging_ffmpeg(tmp_path / "bin", monkeypatch)
        start = asyncio.create_subprocess_exec

        async def started(
            *args: str, stdin: int, stdout: int, stderr: int
        ) -> asyncio.subprocess.Process:
            process = await start(*args, stdin=stdin, stdout=stdout, stderr=stderr)
            await _pid(pid_file)  # the limit starts only once ffmpeg has given its id
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", started)
        monkeypatch.setattr(
            "punt_vox.daemon.programs.loudness_level._MEASURE_TIMEOUT_S", 0.1
        )

        with pytest.raises(TimeoutError):
            await TrackLoudness.measure(tmp_path / "t.mp3")

        assert _reaped(await _pid(pid_file))

    def test_the_gain_reaches_the_target(self) -> None:
        assert TrackLoudness(-24.0, -10.0).gain_to(-18.0, -1.0) == 6.0

    def test_the_gain_stops_at_the_peak_ceiling(self) -> None:
        assert TrackLoudness(-30.0, -4.0).gain_to(-18.0, -1.0) == 3.0

    def test_a_silent_track_gets_no_gain(self) -> None:
        assert TrackLoudness(-math.inf, -math.inf).gain_to(-18.0, -1.0) == 0.0


class TestLoudnessTarget:
    async def test_a_quiet_track_is_raised(self, tmp_path: Path) -> None:
        track = _tone(tmp_path / "t.mp3", -32.0)

        assert await LoudnessTarget().gain_for(track) > 10.0

    async def test_a_track_at_the_target_needs_no_gain(self, tmp_path: Path) -> None:
        track = _tone(tmp_path / "t.mp3", -20.0)
        at = (await TrackLoudness.measure(track)).integrated_lufs

        assert await LoudnessTarget(target_lufs=at).gain_for(track) == 0.0

    async def test_an_unmeasurable_track_gets_no_gain_and_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        track = tmp_path / "t.mp3"
        track.write_bytes(b"not audio")

        assert await LoudnessTarget().gain_for(track) == 0.0
        warnings = [r.getMessage() for r in caplog.records]
        assert any("could not measure" in m and "ffmpeg exited" in m for m in warnings)

    async def test_a_small_cut_to_meet_the_peak_ceiling_is_applied(
        self, tmp_path: Path
    ) -> None:
        track = _tone(tmp_path / "t.mp3", -20.0)
        measured = await TrackLoudness.measure(track)
        target = LoudnessTarget(
            target_lufs=measured.integrated_lufs,
            ceiling_dbtp=measured.true_peak_dbtp - 0.3,
        )

        assert await target.gain_for(track) == pytest.approx(-0.3, abs=0.01)

    async def test_an_all_silent_track_needs_no_gain(self, tmp_path: Path) -> None:
        track = tmp_path / "t.mp3"
        AudioSegment.silent(duration=1000).export(str(track), format="mp3")

        assert await LoudnessTarget().gain_for(track) == 0.0

    async def test_a_missing_ffmpeg_gets_no_gain_and_a_warning(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        track = _tone(tmp_path / "t.mp3", -32.0)
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))

        assert await LoudnessTarget().gain_for(track) == 0.0
        assert any("could not measure" in r.getMessage() for r in caplog.records)

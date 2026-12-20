"""Measure a generated music track and work out the gain that levels it.

ElevenLabs returns each track at whatever loudness the model produced: two
tracks of one album have measured 6.5 LU apart, which the listener hears as a
jump at the track change. ``LoudnessTarget.gain_for`` returns the one linear
gain that brings a track to the target integrated loudness without lifting its
true peak above the ceiling; ``EdgeTrimmedMusic`` hands it to ``EdgeTrim``,
which applies it in the same pass that cuts the dead air, so the track is
re-encoded once.

Loudness is measured by ffmpeg's ``loudnorm`` analysis (ITU-R BS.1770), the
same standard the levels check uses.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, cast, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["LoudnessTarget", "TrackLoudness"]

logger = logging.getLogger(__name__)

# Generated tracks have measured -21 to -14 LUFS; -18 sits between them and
# leaves the chimes more than 10 LU above music at the player's volume.
_TARGET_LUFS: Final = -18.0
_CEILING_DBTP: Final = -1.0
# A smaller correction is inaudible and not worth a re-encode.
_MIN_GAIN_DB: Final = 0.5
_MEASURE_TIMEOUT_S: Final = 120


@final
@dataclass(frozen=True, slots=True)
class TrackLoudness:
    """Integrated loudness (LUFS) and true peak (dBTP) of one track."""

    integrated_lufs: float
    true_peak_dbtp: float

    @classmethod
    async def measure(cls, path: Path) -> Self:
        """Measure ``path`` with ffmpeg's loudnorm analysis.

        Raises:
            OSError: ffmpeg could not be started.
            TimeoutError: ffmpeg did not finish in time; it is killed.
            ValueError: ffmpeg could not read the track, or printed no usable
                loudness report.
        """
        process = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            "loudnorm=print_format=json",
            "-f",
            "null",
            "-",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, raw = await asyncio.wait_for(process.communicate(), _MEASURE_TIMEOUT_S)
        finally:
            # A timeout or a cancelled creation must not leave ffmpeg decoding
            # a track nobody waits for; the wait is shielded so a cancellation
            # still reaps it.
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await asyncio.shield(process.wait())
        stderr = raw.decode("utf-8", errors="replace")
        if process.returncode != 0:
            last = stderr.strip().splitlines()[-1:] or ["no output"]
            msg = f"ffmpeg exited {process.returncode}: {last[0]}"
            raise ValueError(msg)
        return cls.from_report(stderr)

    @classmethod
    def from_report(cls, stderr: str) -> Self:
        """Read the JSON report loudnorm prints at the end of ffmpeg's stderr.

        Raises:
            ValueError: The report is missing, malformed, or lacks a field.
        """
        start, end = stderr.rfind("{"), stderr.rfind("}")
        if start < 0 or end < start:
            msg = "ffmpeg printed no loudnorm report"
            raise ValueError(msg)
        report: object = json.loads(stderr[start : end + 1])
        if not isinstance(report, dict):
            msg = "the loudnorm report is not an object"
            raise ValueError(msg)
        fields = cast("dict[str, object]", report)
        return cls(cls._field(fields, "input_i"), cls._field(fields, "input_tp"))

    @staticmethod
    def _field(report: dict[str, object], name: str) -> float:
        """Return the number loudnorm reported under ``name``.

        loudnorm prints its numbers as JSON strings ("-23.40", "-inf").

        Raises:
            ValueError: The field is absent or not a number.
        """
        if name not in report:
            msg = f"the loudnorm report has no {name}"
            raise ValueError(msg)
        value = report[name]
        if isinstance(value, bool) or not isinstance(value, str | int | float):
            msg = f"the loudnorm report's {name} is not a number: {value!r}"
            raise ValueError(msg)
        return float(value)

    def gain_to(self, target_lufs: float, ceiling_dbtp: float) -> float:
        """Return the gain, in dB, that brings this track to ``target_lufs``.

        The gain never lifts the true peak above ``ceiling_dbtp``. A silent
        track, whose loudness is minus infinity, gets no gain.
        """
        if not math.isfinite(self.integrated_lufs):
            return 0.0
        wanted = target_lufs - self.integrated_lufs
        if not math.isfinite(self.true_peak_dbtp):
            return wanted
        return min(wanted, ceiling_dbtp - self.true_peak_dbtp)


@final
class LoudnessTarget:
    """The loudness every music track is brought to, below a true-peak ceiling."""

    __slots__ = ("_ceiling_dbtp", "_target_lufs")
    _target_lufs: float
    _ceiling_dbtp: float

    def __new__(
        cls, target_lufs: float = _TARGET_LUFS, ceiling_dbtp: float = _CEILING_DBTP
    ) -> Self:
        """Create a target of ``target_lufs`` peaking at most ``ceiling_dbtp``."""
        self = super().__new__(cls)
        self._target_lufs = target_lufs
        self._ceiling_dbtp = ceiling_dbtp
        return self

    async def gain_for(self, path: Path) -> float:
        """Return the gain, in dB, that levels ``path``; 0.0 when none is needed.

        A correction under half a decibel is inaudible and returns 0.0, unless
        it is the cut that keeps the true peak under the ceiling. A track
        ffmpeg cannot measure also returns 0.0, with a warning naming the cause:
        the track still plays at the level it was made, and its edges are still
        trimmed.
        """
        try:
            loudness = await TrackLoudness.measure(path)
        except (OSError, TimeoutError, ValueError) as exc:
            logger.warning("could not measure the loudness of %s: %s", path.name, exc)
            return 0.0
        gain = loudness.gain_to(self._target_lufs, self._ceiling_dbtp)
        needed = loudness.true_peak_dbtp > self._ceiling_dbtp
        return gain if needed or abs(gain) >= _MIN_GAIN_DB else 0.0

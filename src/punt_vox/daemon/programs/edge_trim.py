"""Level a generated music track and cut the dead air at its ends, in one pass.

Generated tracks can open on a couple of seconds of silence and close on a
fade that decays into several more. The playback loop plays each part with a
fresh ``loadfile``, so one track's tail and the next one's lead add up to
audible dead air at every track change. ``EdgeTrimmedMusic`` wraps the music
provider and removes both once, as each track is generated, keeping a few
milliseconds of fade so the cut does not click.

The same pass brings the track to one loudness (``LoudnessTarget``), so every
track of an album plays at the same level and the track is re-encoded once.
Silence is judged after that gain, at a file level: music plays quieter than
its file, so the production recipe passes ``MusicVolume.silence_floor_dbfs``,
the file level below which a fade plays as silence.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from typing import TYPE_CHECKING, Final, Self, final

from pydub.exceptions import CouldntDecodeError, CouldntEncodeError

from punt_vox.daemon._audio import AudioSegment
from punt_vox.daemon.programs.loudness_level import LoudnessTarget

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.provider_protocols import MusicProvider
    from punt_vox.core.types.track_request import TrackRequest

__all__ = ["EdgeTrim", "EdgeTrimmedMusic"]

logger = logging.getLogger(__name__)

# The -50 dBFS floor the nightly levels check uses for silence.
_SILENCE_DBFS: Final = -50.0
_CHUNK_MS: Final = 10
_FADE_MS: Final = 10
# Below this much dead air in total, re-encoding costs more than it saves.
_MIN_CUT_MS: Final = 50
# ElevenLabs delivers mp3_44100_128; re-encode at the same rate.
_BITRATE: Final = "128k"
_LEVEL: Final = LoudnessTarget()


@final
class EdgeTrim:
    """Apply a gain to an MP3 track and trim its leading and trailing silence."""

    __slots__ = ("_silence_dbfs",)
    _silence_dbfs: float

    def __new__(cls, silence_dbfs: float = _SILENCE_DBFS) -> Self:
        """Create a trim that treats audio below ``silence_dbfs`` as dead air."""
        self = super().__new__(cls)
        self._silence_dbfs = silence_dbfs
        return self

    def apply(self, path: Path, gain_db: float = 0.0) -> None:
        """Rewrite ``path`` with ``gain_db`` applied and without its dead air.

        Silence is judged after the gain. A track that needs neither a gain nor
        a cut worth a re-encode is left untouched.

        An all-silent track is left as is: there is no sound to keep. So is one
        that does not decode, for the playback loop to skip as a bad file, and
        one that cannot be rewritten: the rewrite is written beside the track
        and only replaces it once it is complete. Each of those failures loses
        the gain, so each is logged with it.
        """
        try:
            audio = AudioSegment.from_mp3(str(path))
        except (CouldntDecodeError, OSError) as exc:
            logger.warning(
                "could not decode %s (gain %+.1f dB not applied): %s",
                path.name,
                gain_db,
                exc,
            )
            return
        kept = self._kept(audio, gain_db)
        if kept is not None:
            self._rewrite(path, kept, gain_db)

    @staticmethod
    def _rewrite(path: Path, kept: AudioSegment, gain_db: float) -> None:
        """Replace ``path`` with ``kept``, or leave it whole and log why."""
        trimmed = path.with_name(f".{path.name}.trim")
        try:
            kept.export(str(trimmed), format="mp3", bitrate=_BITRATE)
            shutil.copymode(path, trimmed)
            trimmed.replace(path)
        except CouldntEncodeError as exc:
            logger.warning(
                "could not re-encode %s (gain %+.1f dB not applied): %s",
                path.name,
                gain_db,
                exc,
            )
        except OSError as exc:
            logger.warning(
                "could not replace %s with its rewrite (gain %+.1f dB not applied): %s",
                path.name,
                gain_db,
                exc,
            )
        finally:
            # Gone after a successful replace; a leftover that cannot be
            # removed must not cost the intact original.
            with contextlib.suppress(OSError):
                trimmed.unlink(missing_ok=True)

    def _kept(self, audio: AudioSegment, gain_db: float) -> AudioSegment | None:
        """Return ``audio`` with the gain and without its dead air, or None.

        None means the file is better left alone: it is all dead air, or it
        needs neither a gain nor a cut worth a re-encode.
        """
        leveled = audio.apply_gain(gain_db)
        floor = leveled.max_possible_amplitude * 10 ** (self._silence_dbfs / 20)
        lead = self._silent_ms(leveled, floor)
        tail = self._silent_ms(leveled.reverse(), floor)
        if lead + tail >= len(leveled) or (lead + tail < _MIN_CUT_MS and not gain_db):
            return None
        return self._faded(leveled[lead : len(leveled) - tail], lead, tail)

    @staticmethod
    def _faded(kept: AudioSegment, lead: int, tail: int) -> AudioSegment:
        """Fade only the ends that were cut, so a cut does not click.

        An end with sound right up to the boundary keeps its attack or its
        final transient untouched.
        """
        if lead:
            kept = kept.fade_in(_FADE_MS)
        return kept.fade_out(_FADE_MS) if tail else kept

    @staticmethod
    def _silent_ms(audio: AudioSegment, floor: float) -> int:
        """Milliseconds at the start of ``audio`` with no sample above ``floor``.

        ``floor`` is a sample amplitude. A chunk counts as sound when its peak
        crosses it, as ffmpeg's silencedetect judges it, not its average: a
        soft passage whose RMS is a few dB under the floor still has peaks the
        listener hears.
        """
        for start in range(0, len(audio), _CHUNK_MS):
            if audio[start : start + _CHUNK_MS].max > floor:
                return start
        return len(audio)


@final
class EdgeTrimmedMusic:
    """A ``MusicProvider`` whose tracks come back leveled, without dead air."""

    __slots__ = ("_inner", "_level", "_trim")
    _inner: MusicProvider
    _trim: EdgeTrim
    _level: LoudnessTarget

    def __new__(
        cls, inner: MusicProvider, trim: EdgeTrim, level: LoudnessTarget = _LEVEL
    ) -> Self:
        """Wrap ``inner`` so each track it writes is leveled and trimmed."""
        self = super().__new__(cls)
        self._inner = inner
        self._trim = trim
        self._level = level
        return self

    @property
    def model(self) -> str:
        """Return the id of the model that the wrapped provider names."""
        return self._inner.model

    async def generate_track(self, request: TrackRequest, output_path: Path) -> Path:
        """Generate the track, then level and trim it in place."""
        path = await self._inner.generate_track(request, output_path)
        gain_db = await self._level.gain_for(path)
        await asyncio.to_thread(self._trim.apply, path, gain_db)
        return path

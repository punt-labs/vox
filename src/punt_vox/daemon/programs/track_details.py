"""What a player shows of one track: its name, tempo and key, and length."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["TrackDetails"]


@final
@dataclass(frozen=True, slots=True)
class TrackDetails:
    """One track as shown to a listener.

    ``tempo_and_key`` is display text: ``100 BPM, C major``, ``100 BPM``,
    ``D Dorian``, or empty when neither is known.
    """

    title: str
    tempo_and_key: str = ""
    duration_ms: int | None = None  # None when no length could be read
    file: str = ""  # the audio file's name, which tells the track from any other

    def __post_init__(self) -> None:
        """Refuse a track with nothing to call it, or a negative length."""
        if not self.title.strip():
            msg = "a track title must not be blank"
            raise ValueError(msg)
        if self.duration_ms is not None and self.duration_ms < 0:
            msg = f"a track length must not be negative, got {self.duration_ms}"
            raise ValueError(msg)

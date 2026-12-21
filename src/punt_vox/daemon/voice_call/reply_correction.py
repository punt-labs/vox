"""A reply the provider corrected to what it spoke before a cut."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

from punt_vox.daemon.voice_call.spoken_words import SpokenWords

__all__ = ["ReplyCorrection"]


@final
@dataclass(frozen=True, slots=True)
class ReplyCorrection:
    """Which reply was cut, what it said in full, and what was spoken."""

    response_id: str
    original: str
    corrected: str

    def spoken_original(self) -> SpokenWords:
        """Return the reply's full text as the words the echo matcher compares."""
        return SpokenWords(self.original)

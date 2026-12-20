"""Result value type for the synthesis pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SynthesisOutcome"]


@dataclass(frozen=True, slots=True)
class SynthesisOutcome:
    """Consumer-owned temporary audio and whether it was served from cache.

    ``cached`` is ``True`` when the request was served from an existing
    on-disk cache entry (no TTS call) and ``False`` when audio was
    synthesized fresh. The daemon forwards this fact to the client so a
    caller can confirm a cache hit occurred. The consumer removes the file
    through ``OutcomeDiscard``.
    """

    path: Path
    cached: bool

"""Result value type for the synthesis pipeline."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncio
    from pathlib import Path

__all__ = ["SynthesisOutcome"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SynthesisOutcome:
    """Consumer-owned temporary audio and whether it was served from cache.

    ``cached`` is ``True`` when the request was served from an existing
    on-disk cache entry (no TTS call) and ``False`` when audio was
    synthesized fresh. The daemon forwards this fact to the client so a
    caller can confirm a cache hit occurred.
    """

    path: Path
    cached: bool

    def discard(self) -> None:
        """Remove unneeded audio without interrupting playback or recording."""
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Could not remove synthesized audio %s: %s", self.path, exc)

    def discard_after[T](
        self, work: asyncio.Future[T], *, operation: str = "recording write"
    ) -> None:
        """Release audio when a worker is done, even if its caller cancelled."""
        self.discard()
        if not work.cancelled() and (exc := work.exception()) is not None:
            logger.warning("Abandoned %s failed: %s", operation, exc)

"""Synchronous provider invocation and completed direct-play results."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from punt_vox.core.types.direct_play import (
    DirectPlayProvider,
    DirectPlaySource,
    KeyScope,
)
from punt_vox.core.types.provider_protocols import AudioRequest, TTSProvider
from punt_vox.daemon.playback_result import PlaybackResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DirectPlayInvocation:
    """Construct and invoke a direct player inside its provider environment."""

    key_env: KeyScope
    provider_factory: Callable[[], TTSProvider]
    request: AudioRequest

    def run(self) -> int | None:
        """Play synchronously, returning None when the provider opts out."""
        with self.key_env.applied():
            return self._play()

    def _play(self) -> int | None:
        """Dispatch to the direct player this provider offers, if any."""
        provider = self.provider_factory()
        if isinstance(provider, DirectPlaySource):
            return provider.direct_player().play_directly(self.request)
        if isinstance(provider, DirectPlayProvider):
            return provider.play_directly(self.request)
        return None


@dataclass(frozen=True, slots=True)
class DirectPlayResult:
    """A completed direct play's metadata, without the spoken text."""

    provider: str
    chars: int
    elapsed: float
    rc: int

    def publish(self, record: Callable[[PlaybackResult], object]) -> None:
        """Record the completed playback and log its exit status."""
        record(
            PlaybackResult(
                Path(f"<direct:{self.provider}>"),
                self.rc,
                round(self.elapsed, 4),
                "" if self.rc == 0 else f"play_directly rc={self.rc}",
            )
        )
        if self.rc == 0:
            logger.info(
                "spoke %d chars (%.1fs)",
                self.chars,
                self.elapsed,
            )
        else:
            logger.error(
                "Direct-play FAILED: elapsed=%.3fs rc=%d",
                self.elapsed,
                self.rc,
            )

"""How one playback's outcome crosses the wire, with no host path in it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.data_root_boundary import relativize_to_data_root
from punt_vox.daemon.wire_fault import SafeFault
from punt_vox.daemon.wire_text import SafeText

if TYPE_CHECKING:
    from punt_vox.daemon.playback_result import PlaybackResult

__all__ = ["PlaybackWire"]


@final
class PlaybackWire:
    """A :class:`PlaybackResult` as a client may see it.

    The result keeps the raw stderr and the absolute file path for the
    host-local log. Here an in-jail path relativizes to its data root and an
    out-of-jail one is dropped, and the player's stderr is stripped of host
    paths by :class:`SafeText`. The rc, the elapsed time and the timestamp are
    service verdicts and cross as they are.
    """

    __slots__ = ("_result",)

    _result: PlaybackResult

    def __new__(cls, result: PlaybackResult) -> Self:
        """Present *result* for the wire."""
        self = super().__new__(cls)
        self._result = result
        return self

    def failure_detail(self) -> str:
        """Return why playback failed, with every host path stripped."""
        return SafeText.of(self._result.failure_detail()).text

    def fault(self) -> SafeFault:
        """Return the fault: the client sees the stripped detail, the log the raw."""
        return SafeFault(
            f"playback failed: {self.failure_detail()}",
            f"playback failed: {self._result.failure_detail()}",
        )

    def health_dict(self) -> dict[str, object]:
        """Serialize for the authenticated health payload."""
        rel = relativize_to_data_root(self._result.path)
        return {
            "file": None if rel is None else str(rel.path),
            "rc": self._result.rc,
            "elapsed_s": self._result.elapsed_s,
            "stderr": SafeText.of(self._result.stderr).text,
            "ts": self._result.ts,
        }

    def __repr__(self) -> str:
        return f"PlaybackWire({self._result!r})"

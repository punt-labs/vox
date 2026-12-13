"""What became of a chime or a stored recording voxd was asked to play."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Self

__all__ = ["PlayResult"]


@dataclass(frozen=True, slots=True)
class PlayResult:
    """What became of a chime or a stored recording voxd was asked to play.

    ``dropped`` names what kept the daemon from playing it (a live voice
    call); nothing was heard, so it is not a success to report as one.
    """

    NOT_PLAYED: ClassVar[str] = "not played: a voice call took the output"

    dropped: str | None = None  # None: the daemon played it.
    queued: bool = False  # Accepted behind earlier audio; not yet playing.

    @classmethod
    def from_terminal(cls, terminal: dict[str, Any]) -> Self:  # a decoded frame
        """Build the result from the last frame (empty: none came)."""
        dropped = terminal.get("dropped")
        return cls(
            dropped=dropped if isinstance(dropped, str) else None,
            queued=terminal.get("type") == "queued",
        )

    def played_fields(self, ref: str) -> dict[str, object]:
        """Return the response fields for recording *ref*: played, or dropped."""
        if self.dropped is None:
            return {"played": ref}
        return {"played": False, "dropped": self.dropped, "message": self.NOT_PLAYED}

    def shown(self, ref: str) -> str:
        """Return the line that tells the user what became of recording *ref*."""
        if self.dropped is None:
            return f"played store recording {ref} on the daemon host"
        return self.NOT_PLAYED

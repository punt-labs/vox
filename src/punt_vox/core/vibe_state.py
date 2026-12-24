"""The whole vibe of a repo or a session, and what a change makes of it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.vibe import VALID_VIBE_MODES

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject
    from punt_vox.core.vibe import VibeChange

__all__ = ["VibeState"]


@final
@dataclass(frozen=True, slots=True)
class VibeState:
    """A detection mode with the mood and tags that go with it."""

    mode: str = "auto"
    mood: str | None = None  # None: no mood is set.
    tags: str | None = None  # None: no expressive tags are set.

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a vibe; a mistyped field or an unknown mode raises ``ValueError``."""
        mode = frame.require_str("mode")
        if mode not in VALID_VIBE_MODES:
            msg = f"unknown vibe mode {mode!r}"
            raise ValueError(msg)
        return cls(mode=mode, mood=frame.opt_str("mood"), tags=frame.opt_str("tags"))

    def to_wire(self) -> dict[str, object]:
        """Return the vibe with the parts that are set, by name."""
        parts = (("mode", self.mode), ("mood", self.mood), ("tags", self.tags))
        return {name: value for name, value in parts if value is not None}

    def after(self, change: VibeChange) -> VibeState:
        """Return the vibe *change* makes of this one; what it leaves out stays."""
        fields = change.resolve()
        return VibeState(
            mode=fields.get("vibe_mode", self.mode),
            mood=fields.get("vibe", self.mood) or None,
            tags=fields.get("vibe_tags", self.tags) or None,
        )

    def fields(self) -> dict[str, object]:
        """Return the vibe under the names a status reading shows it by."""
        return {"vibe_mode": self.mode, "vibe": self.mood, "vibe_tags": self.tags}

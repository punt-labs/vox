"""Authoritative resolution of a vibe change into config field updates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.frontmatter_block import FrontmatterBlock
from punt_vox.core.types.errors import ConfigValueError

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

VALID_VIBE_MODES: frozenset[str] = frozenset({"auto", "manual", "off"})

__all__ = ["VALID_VIBE_MODES", "VibeChange"]


@final
@dataclass(frozen=True, slots=True)
class VibeChange:
    """A requested vibe change: an optional mood, tags, and detection mode.

    Resolving yields the authoritative config updates -- ``/vibe`` is the
    single source of truth for the vibe cluster:

    - ``auto`` / ``off`` clear the whole cluster so nothing stale survives.
    - A manual mood clears stale tags unless tags are supplied alongside it:
      a mood alone resets ``vibe_tags`` to empty; a mood with tags records
      them.  Tags without a mood update ``vibe_tags`` alone.
    - Any mode change resets the nudge cadence counter.
    """

    mood: str | None = None  # None: the change does not name a mood.
    tags: str | None = None  # None: the change does not name tags.
    mode: str | None = None  # None: the detection mode stays as it is.

    @classmethod
    def from_cli(cls, mood: str) -> Self:
        """Use a standalone mood as one expressive cue, without an agent.

        Raises:
            ConfigValueError: If a manual mood has no cue text, or holds a
                character the settings files cannot store.
        """
        if mood in ("auto", "off"):
            return cls(mood=None, tags=None, mode=mood)
        cue = " ".join(mood.translate(str.maketrans("[]", "  ")).split())
        if not cue:
            msg = "Mood must contain a spoken delivery cue."
            raise ConfigValueError(msg)
        FrontmatterBlock.validate_value(mood)
        return cls(mood=mood, tags=f"[{cue}]", mode="manual")

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a change; a field of the wrong type raises ``ValueError``."""
        return cls(
            mood=frame.opt_str("mood"),
            tags=frame.opt_str("tags"),
            mode=frame.opt_str("mode"),
        )

    def to_wire(self) -> dict[str, str]:
        """Return the parts this change names, by name."""
        parts = (("mood", self.mood), ("tags", self.tags), ("mode", self.mode))
        return {name: value for name, value in parts if value is not None}

    def validate(self) -> None:
        """Raise ``ValueError`` when the change names nothing or an unknown mode.

        Raises:
            ValueError: If no part is named, or mode is not a supported vibe mode.
        """
        if not self.to_wire():
            msg = "Provide at least one of: mood, tags, mode."
            raise ValueError(msg)
        if self.mode is not None and self.mode not in VALID_VIBE_MODES:
            msg = f"Invalid mode {self.mode!r}. Use auto/manual/off."
            raise ValueError(msg)

    def resolve(self) -> dict[str, str]:
        """Return the config field updates for this change.

        Raises:
            ValueError: If the change names nothing or an unknown mode.
        """
        self.validate()
        updates: dict[str, str] = {}
        if self.mode in ("auto", "off"):
            updates.update(vibe="", vibe_tags="")
        elif self.mood is not None:
            updates["vibe"] = self.mood
            updates["vibe_tags"] = self.tags if self.tags is not None else ""
        elif self.tags is not None:
            updates["vibe_tags"] = self.tags
        if self.mode is not None:
            updates["vibe_mode"] = self.mode
            updates["vibe_nudge_turns"] = "0"
        return updates

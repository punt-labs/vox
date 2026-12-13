"""The source a queued start or stop leaves behind once the writer applies it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["SourceProjection"]


@final
@dataclass(frozen=True, slots=True)
class SourceProjection:
    """Whether the source is on after a queued change, and which albums it spans."""

    is_active: bool
    locators: frozenset[str]

    @classmethod
    def idle(cls) -> SourceProjection:
        """Return the projection of a stop: nothing plays, no album is spanned."""
        return cls(is_active=False, locators=frozenset())

"""What ``show`` reports: the parts of one program, and the tracks it lacks.

A part has two numbers. ``part`` counts the finished parts from 1 and is what
``play --part`` takes; ``track`` is the part's place in the script. They differ
once a track before it has failed or is not made.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["FaultState", "PartFault", "PartView", "ProgramView"]


@final
class FaultState(StrEnum):
    """Why a program lacks a track: it failed for good, or can still be made."""

    FAILED = "failed"
    UNMADE = "unmade"

    @property
    def words(self) -> str:
        """Return the state as a person reads it."""
        return "not made" if self is FaultState.UNMADE else self.value


@final
@dataclass(frozen=True, slots=True)
class PartView:
    """One finished part: its two numbers, its title and its length."""

    part: int
    track: int
    title: str
    duration_ms: int | None  # None: the length was not recorded

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse one part.

        Raises:
            ValueError: If a field is missing or has the wrong type.
        """
        return cls(
            obj.require_int("part"),
            obj.require_int("track"),
            obj.require_str("title"),
            obj.opt_int("duration_ms"),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the part as a reply carries it."""
        return {
            "part": self.part,
            "track": self.track,
            "title": self.title,
            "duration_ms": self.duration_ms,
        }

    def display_line(self) -> str:
        """Return the part as one line of text."""
        return f"part {self.part}: {self.title}{self._length()}"

    def _length(self) -> str:
        if self.duration_ms is None:
            return ""
        minutes, seconds = divmod(round(self.duration_ms / 1000), 60)
        return f" ({minutes}:{seconds:02d})"


@final
@dataclass(frozen=True, slots=True)
class PartFault:
    """One track the program lacks, and why."""

    track: int
    state: FaultState
    reason: str  # "" when none was recorded

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse one fault.

        Raises:
            ValueError: If a field is missing, has the wrong type, or names an
                unknown state.
        """
        return cls(
            obj.require_int("track"),
            FaultState(obj.require_str("state")),
            obj.require_str("reason"),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the fault as a reply carries it."""
        return {"track": self.track, "state": self.state, "reason": self.reason}

    def display_line(self) -> str:
        """Return the fault as one line of text."""
        why = f": {self.reason}" if self.reason else ""
        return f"track {self.track} {self.state.words}{why}"


@final
@dataclass(frozen=True, slots=True)
class ProgramView:
    """One program: its ``list`` row, its finished parts and its faults."""

    summary: ProgramSummary
    parts: tuple[PartView, ...]
    faults: tuple[PartFault, ...]

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse a ``show`` reply.

        Raises:
            ValueError: If a field is missing or has the wrong type.
        """

        def rows[T](field: str, build: Callable[[JsonObject], T]) -> tuple[T, ...]:
            items = obj.require_list(field)
            return tuple(build(JsonObject.coerce(item, field)) for item in items)

        return cls(
            ProgramSummary.from_wire(obj.require_object("program")),
            rows("parts", PartView.from_wire),
            rows("faults", PartFault.from_wire),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the fields of a ``show`` reply."""
        return {
            "program": self.summary.to_wire(),
            "parts": [part.to_wire() for part in self.parts],
            "faults": [fault.to_wire() for fault in self.faults],
        }

    def display(self) -> str:
        """Return the program as text, one line for each part and fault."""
        lines = [
            *(part.display_line() for part in self.parts),
            *(fault.display_line() for fault in self.faults),
            *self.summary.unrecorded,
        ]
        return "\n".join((self.summary.display_line(), *(f"  {x}" for x in lines)))

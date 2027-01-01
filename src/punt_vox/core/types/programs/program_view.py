"""What ``show`` reports: the parts of one program, and the tracks it lacks.

A part has two numbers. ``part`` counts the finished parts from 1 and is what
``play --part`` takes; ``track`` is the part's place in the script. They differ
once a track before it has failed or is not made.

The reply gives each text once. Parts made together share one entry of
``origins``, and a part whose prompt begins with the base prompt of its entry has
only the rest, as ``variation``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from itertools import groupby
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

__all__ = ["FaultState", "PartFault", "PartView", "ProgramView"]

_NO_RECORDS: Final = (
    "voxd runs an older version, which cannot show how the tracks were made:"
    " upgrade vox where voxd runs, then restart voxd"
)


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
    """One finished part: its two numbers, its title, its length and its making."""

    part: int
    track: int
    title: str
    duration_ms: int | None  # None: the length was not recorded
    prompt: str = ""  # the complete prompt; "" when it is not known
    origin: TrackOrigin = NO_ORIGIN
    unreadable: str = ""  # why the tags of its file cannot be read

    @classmethod
    def from_wire(cls, obj: JsonObject, origin: TrackOrigin = NO_ORIGIN) -> Self:
        """Parse one part, made as ``origin`` says.

        Raises:
            ValueError: If a field is missing or has the wrong type.
        """
        prompt = obj.opt_str("prompt") or ""
        variation = obj.opt_str("variation")
        if variation is not None:
            base = origin.base_prompt
            prompt = f"{base} {variation}" if variation else base
        return cls(
            obj.require_int("part"),
            obj.require_int("track"),
            obj.require_str("title"),
            obj.opt_int("duration_ms"),
            prompt,
            origin,
            obj.opt_str("unreadable") or "",
        )

    def to_wire(self) -> dict[str, object]:
        """Return the part as a reply carries it, without its origin."""
        record: dict[str, object] = {
            "part": self.part,
            "track": self.track,
            "title": self.title,
            "duration_ms": self.duration_ms,
        }
        variation = self._variation()
        if variation is not None:
            record["variation"] = variation
        elif self.prompt:
            record["prompt"] = self.prompt
        if self.unreadable:
            record["unreadable"] = self.unreadable
        return record

    # None: the prompt is not the base prompt, alone or with a variation after it.
    def _variation(self) -> str | None:
        """Return what follows the base prompt in the prompt; "" for nothing."""
        base = self.origin.base_prompt
        if not base:
            return None
        if self.prompt == base:
            return ""
        rest = self.prompt.removeprefix(f"{base} ")
        return rest if rest and rest != self.prompt else None

    @property
    def lacks_origin(self) -> bool:
        """Return whether the file was read and says nothing of how it was made."""
        return not (self.unreadable or self.origin.is_known)

    def display_line(self) -> str:
        """Return the part as one line of text, with its track where that differs."""
        track = "" if self.part == self.track else f" (track {self.track})"
        fault = f" (tags not readable: {self.unreadable})" if self.unreadable else ""
        return f"part {self.part}{track}: {self.title}{self._length()}{fault}"

    def prompt_line(self) -> str:
        """Return the prompt as text, without its base; "" when nothing is left."""
        variation = self._variation()
        own = self.prompt if variation is None else variation
        return f"prompt: {own}" if own else ""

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
    has_records: bool = True  # False: the reply of a voxd too old to send origins

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse a ``show`` reply.

        Raises:
            ValueError: If a field is missing or has the wrong type.
        """

        def rows[T](field: str, build: Callable[[JsonObject], T]) -> tuple[T, ...]:
            items = obj.require_list(field)
            return tuple(build(JsonObject.coerce(item, field)) for item in items)

        has_records = obj.opt_value("origins") is not None
        shared = rows("origins", _shared_origin) if has_records else ()
        made = {number: origin for numbers, origin in shared for number in numbers}
        return cls(
            ProgramSummary.from_wire(obj.require_object("program")),
            rows(
                "parts",
                lambda part: PartView.from_wire(
                    part, made.get(part.require_int("part"), NO_ORIGIN)
                ),
            ),
            rows("faults", PartFault.from_wire),
            has_records,
        )

    def to_wire(self) -> dict[str, object]:
        """Return the fields of a ``show`` reply, each text of the record once."""
        return {
            "program": self.summary.to_wire(),
            "parts": [part.to_wire() for part in self.parts],
            "faults": [fault.to_wire() for fault in self.faults],
            "origins": [
                {"parts": numbers, **origin.to_wire()}
                for origin, numbers in self._origins().items()
            ],
        }

    @property
    def warning(self) -> str | None:  # None: there is nothing to warn of
        """Return what to do when voxd is too old to send the records."""
        return None if self.has_records else _NO_RECORDS

    def _origins(self) -> dict[TrackOrigin, list[int]]:
        """Return each distinct record with the numbers of the parts it covers."""
        origins: dict[TrackOrigin, list[int]] = {}
        for part in self.parts:
            if part.origin.is_known:
                origins.setdefault(part.origin, []).append(part.part)
        return origins

    def display(self) -> str:
        """Return the program as text: its parts, its faults, then the records."""
        lines = [
            *(line for part in self.parts for line in _part_lines(part)),
            *(fault.display_line() for fault in self.faults),
            *self.summary.unrecorded,
            *self._record_lines(),
            *self._album_tags(),
        ]
        return "\n".join((self.summary.display_line(), *(f"  {x}" for x in lines)))

    def _record_lines(self) -> Iterator[str]:
        """Yield each record under the parts that were made so."""
        for origin, numbers in self._origins().items():
            yield f"made from ({_spans(numbers)}):"
            yield from map(_indented, origin.display_lines())

    def _album_tags(self) -> Iterator[str]:
        """Yield the album's own style and mood, if a part has no record of any.

        They are called tags of the album because either may be a stand-in.
        """
        summary = self.summary
        tags = {"style": summary.style, "mood": summary.vibe}
        known = ", ".join(f"{name} {value}" for name, value in tags.items() if value)
        if known and any(part.lacks_origin for part in self.parts):
            yield f"album tags: {known}"


def _shared_origin(obj: JsonObject) -> tuple[tuple[object, ...], TrackOrigin]:
    """Return the numbers of the parts that share a record, and the record."""
    return obj.require_list("parts"), TrackOrigin.from_wire(obj)


def _part_lines(part: PartView) -> Iterator[str]:
    yield part.display_line()
    if line := part.prompt_line():
        yield _indented(line)


def _indented(text: str) -> str:
    """Return ``text`` under the line before it, its own later lines further in."""
    return "  " + text.replace("\n", "\n      ")


def _spans(numbers: Iterable[int]) -> str:
    """Return ascending part numbers as text: ``part 3`` or ``parts 1-2, 5``."""
    # Consecutive numbers keep the same distance from their place in the list.
    runs = [
        [number for _, number in run]
        for _, run in groupby(enumerate(numbers), lambda pair: pair[1] - pair[0])
    ]
    spans = [f"{run[0]}-{run[-1]}" if len(run) > 1 else f"{run[0]}" for run in runs]
    is_one = len(runs) == 1 and len(runs[0]) == 1
    return f"{'part' if is_one else 'parts'} {', '.join(spans)}"

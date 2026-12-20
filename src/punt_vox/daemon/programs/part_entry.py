"""One Part's on-disk manifest record -- its index, file, outcome and request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, final

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.programs.part import Part, PartStatus

__all__ = ["PartEntry"]


@final
@dataclass(frozen=True, slots=True)
class PartEntry:
    """One Part's on-disk record: intrinsic index, file, status, and outcome.

    A ``ready`` entry carries a ``duration_ms`` and no reason; a ``failed``
    entry carries a ``reason`` and no duration. Both optionals are the
    documented shape of the two mutually-exclusive outcomes -- ``duration_ms``
    is absent precisely when the Part never produced audio, and ``reason`` is
    absent precisely when it succeeded. ``prompt`` is the request the Part was
    made from, kept with the Part so it can be read back or made again.
    """

    index: int
    file: str
    status: PartStatus
    duration_ms: int | None = None  # present iff status is READY
    reason: str | None = None  # present iff status is FAILED
    prompt: str | None = None  # the request text; absent where none was recorded

    @property
    def is_ready(self) -> bool:
        """Return whether this entry is a playable, ready Part."""
        return self.status is PartStatus.READY

    def as_part(self) -> Part:
        """Return the domain :class:`Part` this entry addresses.

        The file name is the content-addressed identity; the intrinsic index
        is the stable ``playlist:N`` position.
        """
        return Part(self.file, self.index)

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form, omitting each absent optional."""
        record: dict[str, object] = {
            "index": self.index,
            "file": self.file,
            "status": self.status.value,
        }
        optional = {
            "duration_ms": self.duration_ms,
            "reason": self.reason,
            "prompt": self.prompt,
        }
        record.update(
            (key, value) for key, value in optional.items() if value is not None
        )
        return record

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build an entry from a wire object, raising on a malformed record.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(
            index=obj.require_int("index"),
            file=obj.require_str("file"),
            status=PartStatus(obj.require_str("status")),
            duration_ms=obj.opt_int("duration_ms"),
            reason=obj.opt_str("reason"),
            prompt=obj.opt_str("prompt"),
        )

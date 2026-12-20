"""The format-neutral "Part N of M" view of what is playing.

"Part N of M" reads the same for a playlist track, podcast segment, or
audiobook chapter. It round-trips through JSON so the value crosses the
``voxd`` wire to any client (PY-EH-8 on deserialize).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, final

from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["NowPlaying"]


@final
@dataclass(frozen=True, slots=True)
class NowPlaying:
    """The playing Part's position in the ordered pool -- "Part ``index`` of ``of``".

    ``index`` is the 1-based *position* of the playing Part in the ordered pool and
    ``of`` is the pool's size, so ``index <= of`` always holds -- it is a
    position-of-count, not an intrinsic track number, so a gapped pool never
    reports a nonsensical "4 of 3".
    """

    index: int  # 1-based position of the playing Part in the ordered pool
    of: int  # total Parts currently in the pool (the "M" in "N of M")

    def position(self, *, paused: bool) -> str:
        """Return ``playing N of M``, or ``paused N of M`` while held.

        A suspended source is not advancing, so reporting it as playing would
        tell a caller the wrong story about a Program that has stopped moving.
        """
        verb = "paused" if paused else "playing"
        return f"{verb} {self.index} of {self.of}"

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form."""
        return {"index": self.index, "of": self.of}

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a now-playing view from a wire object, raising on a bad record.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(index=obj.require_int("index"), of=obj.require_int("of"))

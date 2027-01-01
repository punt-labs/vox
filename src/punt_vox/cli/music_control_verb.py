"""``ControlVerb`` -- a program command and how it reports itself.

The verbs that make and play programs (``create``, ``play``, ``stop`` and the
transport steps) differ only in their name and the line to print when
the daemon acks without a reason of its own. Pairing the two here, with the
payload each builds, keeps that pair from being threaded through the surface as
two loose arguments and keeps a new verb to one constant.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.core.types.programs import Format
    from punt_vox.core.types.programs.control import CommandOutcome

__all__ = [
    "BACK",
    "CREATE",
    "FORWARD",
    "PAUSE",
    "PLAY",
    "PREV",
    "RESUME",
    "STEP",
    "STOP",
    "ControlVerb",
]

_NO_NOTES: Mapping[str, str] = MappingProxyType({})


@final
@dataclass(frozen=True, slots=True)
class ControlVerb:
    """One control command: its name and its daemon-is-silent fallback line."""

    name: str
    phrase: str  # may hold {kind}, the command group's name, such as "music"

    def line(self, kind: Format) -> str:
        """Return what to print when the daemon gives no line of its own."""
        text = self.phrase.format(kind=kind.label)
        return text[:1].upper() + text[1:]

    def payload(
        self,
        kind: Format,
        outcome: CommandOutcome,
        notes: Mapping[str, str] = _NO_NOTES,
    ) -> tuple[dict[str, object], str]:
        """Return the JSON record and the human text reporting *outcome*.

        Both carry the same text: the daemon's own reason when it gave one, else
        this verb's line. A reject that explains itself in prose and says
        nothing in JSON is a failure a ``--json`` client cannot diagnose, so the
        reason goes in both channels or neither. The same holds for *notes*,
        the request's advisories: each is a JSON field and a ``key: text`` line.
        A creation also names the program and what it is based on, which the JSON
        has as fields.
        """
        line = outcome.display(self.line(kind))
        lines = [line]
        if outcome.album is not None and outcome.album_id is not None:
            lines.append(f"program: {outcome.album} [{outcome.album_id}]")
        if outcome.based_on.is_known:
            lines.append(f"based on: {outcome.based_on.display()}")
        lines += [f"{key}: {note}" for key, note in notes.items()]
        record = {
            kind.label: self.name,
            **outcome.to_dict(notes),
            "message": line,
        }
        return record, "\n".join(lines)


CREATE = ControlVerb(
    "create", "making tracks; `vox {kind} show <program>` lists the finished ones."
)
STOP = ControlVerb("stop", "{kind} stopped.")
PLAY = ControlVerb("play", "Playing selection.")
STEP = ControlVerb("next", "Advancing to another part.")
PREV = ControlVerb("prev", "Previous.")
BACK = ControlVerb("back", "Back 10 seconds.")
FORWARD = ControlVerb("forward", "Forward 10 seconds.")
PAUSE = ControlVerb("pause", "Paused.")
RESUME = ControlVerb("resume", "Resumed.")

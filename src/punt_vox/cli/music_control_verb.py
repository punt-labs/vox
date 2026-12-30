"""``ControlVerb`` -- a music control command and how it reports itself.

The verbs that drive the running Program (``on``, ``stop``, ``play``, and the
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

    from punt_vox.core.types.programs.control import CommandOutcome

__all__ = [
    "BACK",
    "FORWARD",
    "ON",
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
    """One control command: its wire name and its daemon-is-silent fallback line."""

    name: str
    phrase: str

    def payload(
        self, outcome: CommandOutcome, notes: Mapping[str, str] = _NO_NOTES
    ) -> tuple[dict[str, object], str]:
        """Return the JSON record and the human text reporting *outcome*.

        Both carry the same text: the daemon's own reason when it gave one, else
        this verb's phrase. A reject that explains itself in prose and says
        nothing in JSON is a failure a ``--json`` client cannot diagnose, so the
        reason goes in both channels or neither. The same holds for *notes*,
        the request's advisories: each is a JSON field and a ``key: text`` line.
        """
        line = outcome.display(self.phrase)
        text = "\n".join((line, *map("{}: {}".format, notes, notes.values())))
        record = {"music": self.name, **outcome.to_dict(), **notes, "message": line}
        return record, text


ON = ControlVerb("on", "Making tracks; play once `vox music list` shows a track.")
STOP = ControlVerb("stop", "Music stopped.")
PLAY = ControlVerb("play", "Playing selection.")
STEP = ControlVerb("next", "Advancing to another part.")
PREV = ControlVerb("prev", "Previous.")
BACK = ControlVerb("back", "Back 10 seconds.")
FORWARD = ControlVerb("forward", "Forward 10 seconds.")
PAUSE = ControlVerb("pause", "Paused.")
RESUME = ControlVerb("resume", "Resumed.")

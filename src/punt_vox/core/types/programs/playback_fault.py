"""The player-fault wire value types -- an observability surface, not a state.

A player fault is deliberately **not** a Z Program transition: the Part stays
ready and the playback cursor stays put, so the domain state machine is
untouched. But a client must still see that audio is not reaching the speakers,
so the loop or the mpv supervisor records the fault and
:class:`~punt_vox.core.types.programs.status.ProgramStatus` surfaces it. Reading a
daemon log is never a client interface.

Two families of fault share this surface, tagged by :class:`PlaybackFaultKind`:
a *per-part* fault (``TRACK_ERROR`` -- the part file is missing, refused
or unreadable, or mpv reported it bad),
and the *process-level* mpv faults that describe the one persistent player's
lifecycle -- ``PLAYER_UNAVAILABLE`` (mpv could not be started or did not take a
load, and is tried again), ``PLAYER_CRASH`` (mpv died and is being restarted), and
``PLAYER_FAILED`` (the restart cap was exceeded: mpv never came up, or not again).
Two describe the selection rather than the player: ``NOTHING_TO_PLAY`` records that
playback stopped because the selection's albums hold no finished track -- deleted
underneath -- and ``ALBUM_UNREADABLE`` that an album's manifest could not be read:
playback serves the parts it last read, and when none was ever read the reason says
"no parts read yet". A fault that names no single part carries ``part_index == 0``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["PlaybackFault", "PlaybackFaultKind"]

_PROCESS_LEVEL_INDEX = 0
"""``part_index`` for a process-level (not part-specific) mpv fault."""


class PlaybackFaultKind(StrEnum):
    """Which class of player fault a :class:`PlaybackFault` records."""

    # The part file is missing, refused or unreadable, or mpv reported it bad.
    TRACK_ERROR = "track_error"
    PLAYER_UNAVAILABLE = "player_unavailable"  # mpv not up yet; it is tried again
    PLAYER_CRASH = "player_crash"  # mpv died mid-playback; a restart is under way
    PLAYER_FAILED = "player_failed"  # the restart cap was exceeded: mpv stays away
    NOTHING_TO_PLAY = "nothing_to_play"  # no album in the selection has a track
    ALBUM_UNREADABLE = "album_unreadable"  # an album's manifest could not be read

    @property
    def is_silent(self) -> bool:
        """Return whether nothing sounds: mpv is not there, or no track is left."""
        return self in (
            PlaybackFaultKind.PLAYER_UNAVAILABLE,
            PlaybackFaultKind.PLAYER_CRASH,
            PlaybackFaultKind.PLAYER_FAILED,
            PlaybackFaultKind.NOTHING_TO_PLAY,
        )


@final
@dataclass(frozen=True, slots=True)
class PlaybackFault:
    """A player fault: which Part it happened for, its kind, and why."""

    part_index: int  # the intrinsic index of the Part, or 0 for a process-level fault
    reason: str  # the human-readable diagnostic (the sanitized error text)
    kind: PlaybackFaultKind  # per-part track error vs a process-level mpv fault

    @classmethod
    def process_level(cls, reason: str, kind: PlaybackFaultKind) -> Self:
        """Build a process-level mpv fault, tied to no single part (index 0)."""
        return cls(part_index=_PROCESS_LEVEL_INDEX, reason=reason, kind=kind)

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form -- the wire shape a client reads."""
        return {
            "part_index": self.part_index,
            "reason": self.reason,
            "kind": self.kind.value,
        }

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a fault from a wire object, raising on a malformed record.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(
            part_index=obj.require_int("part_index"),
            reason=obj.require_str("reason"),
            kind=PlaybackFaultKind(obj.require_str("kind")),
        )

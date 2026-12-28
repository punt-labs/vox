"""Represent format-neutral, daemon-authoritative playback status.

CLI and MCP clients share this view. It reports playback only: what plays,
where in the program, and whether the player faulted. Tracks being made and
tracks that failed ride along as one-line ``creation`` notes the daemon
builds from the catalog.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["ProgramStatus"]

_TRACK_ERROR: Final = PlaybackFaultKind.TRACK_ERROR


@final
@dataclass(frozen=True, slots=True)
class ProgramStatus:
    """What the daemon is playing right now, regardless of format.

    ``name is None`` means the daemon is idle: nothing plays.
    """

    format: Format
    mode: Mode
    name: ProgramName | None = None  # None means the daemon is idle
    now_playing: NowPlaying | None = None  # None when nothing is playing
    # None means the player is healthy; a fault means a Part could not be spawned
    # (missing afplay/ffplay, or an OS limit) -- observable, not a Program state.
    playback_error: PlaybackFault | None = None
    # True while the active source is suspended in place (transport pause); the
    # cursor is held and never auto-advances. Idle is never paused.
    paused: bool = False
    # Creation news from the catalog: albums being made, tracks failed or not
    # recorded, albums that cannot be read. One line each; empty when all is well.
    creation: tuple[str, ...] = ()

    @classmethod
    def idle(cls) -> Self:
        """Return the status of an idle daemon: nothing plays."""
        return cls(format=Format.PLAYLIST, mode=Mode.OFF)

    @classmethod
    def radio(
        cls,
        name: ProgramName | None,
        now_playing: NowPlaying | None,
        playback_error: PlaybackFault | None = None,
    ) -> Self:
        """Assemble the status of a program playing from the catalog.

        ``name`` is the playback's display handle; ``now_playing`` is the
        cursor's position. A track can still fault (a missing or corrupt file
        exits non-zero), so the daemon's live ``playback_error`` is surfaced
        here, never invisible to a client.
        """
        return cls(
            format=Format.PLAYLIST,
            mode=Mode.PLAYING,
            name=name,
            now_playing=now_playing,
            playback_error=playback_error,
        )

    @property
    def is_idle(self) -> bool:
        """Return whether nothing plays (the daemon holds no program)."""
        return self.name is None

    @property
    def is_playing(self) -> bool:
        """Return whether a Part is playing (the single audible gate).

        A selection whose tracks are gone keeps its name and mode with no part
        under the cursor; that is not playing.
        """
        return self.mode is Mode.PLAYING and self.now_playing is not None

    def summary(self) -> str:
        """Return the human render of this status: one headline line.

        Every surface that reports music state in prose -- the ``music`` MCP
        tool's ``status`` verb and ``vox music status`` -- prints this, so a
        caller who reads one is never told a different story by the other.
        """
        headline = (
            "Nothing playing."
            if self.name is None
            else f"{self.name.value} [{self.format.label}] — {self._transport}"
        )
        return "\n".join([headline, *(f"  {note}" for note in self.creation)])

    @property
    def _transport(self) -> str:
        """Return the transport phrase: a position or ``stopped``, and any fault."""
        now, fault = self.now_playing, self.playback_error
        phrase = "stopped" if now is None else now.position(paused=self.paused)
        if fault is None:
            return phrase
        if now is None or not self.paused or fault.kind is not _TRACK_ERROR:
            return f"{phrase}: {fault.reason}"
        # A pause holds the cursor on the bad track, so nothing moves by itself.
        return (
            f"{phrase}: this track cannot be played ({fault.reason}); "
            f"{self._way_out(now)}"
        )

    @staticmethod
    def _way_out(now: NowPlaying) -> str:
        """Return what leaves a held track that cannot be played.

        Next does nothing on the last track, and a program of one track has no
        other to move on to.
        """
        if now.of == 1:
            return "resume tries it again"
        return "resume moves on" if now.index == now.of else "resume or next moves on"

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form -- the wire shape every client reads.

        An absent ``name`` (the idle daemon) is omitted, matching the codebase's
        omit-the-absent-optional convention; ``now_playing`` is an explicit
        ``null`` because a client branches on "playing vs not" every call.
        """
        record: dict[str, object] = {
            "format": self.format.value,
            "mode": self.mode.value,
            "now_playing": None
            if self.now_playing is None
            else self.now_playing.to_dict(),
            "playback_error": None
            if self.playback_error is None
            else self.playback_error.to_dict(),
            "paused": self.paused,
            "creation": list(self.creation),
        }
        if self.name is not None:
            record["name"] = self.name.value
        return record

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a status from a wire object, raising on a malformed record.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        now = obj.opt_object("now_playing")
        fault = obj.opt_object("playback_error")
        return cls(
            format=Format(obj.require_str("format")),
            mode=Mode(obj.require_str("mode")),
            name=cls._name_of(obj.opt_str("name")),
            now_playing=None if now is None else NowPlaying.from_wire(now),
            playback_error=None if fault is None else PlaybackFault.from_wire(fault),
            paused=obj.opt_bool("paused") or False,
            creation=obj.opt_strings("creation"),
        )

    @staticmethod
    def _name_of(raw: str | None) -> ProgramName | None:
        """Return the Program name, or ``None`` for the idle daemon."""
        return None if raw is None else ProgramName(raw)

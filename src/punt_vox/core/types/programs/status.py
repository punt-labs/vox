"""Represent format-neutral, daemon-authoritative playback status.

CLI and MCP clients share this view. It reports playback only: what plays,
where in the program, and whether the player faulted. Tracks being made and
tracks that failed ride along as one-line ``creation`` notes the daemon
builds from the catalog.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Final, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["ProgramStatus"]

_TRACK_ERROR: Final = PlaybackFaultKind.TRACK_ERROR


@final
@dataclass(frozen=True, slots=True)
class ProgramStatus:
    """What the daemon is playing right now, regardless of format.

    ``name is None`` means the daemon is idle: nothing plays. A ``playback_error``
    then says why the last track of the program before could not be played.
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
    # True while a voice call holds the music, which a resume cannot end.
    call_held: bool = False
    # True while the loaded track is no longer in the album: it is still playing
    # or paused, but has no position, so ``now_playing`` is None.
    unlisted: bool = False
    # What people call ``name``, which only finds the album: "Hard-Won Calm" for
    # ``hard-won-calm-3bc817``. None when the daemon is idle or knows no better.
    title: str | None = None
    # Creation news from the catalog: albums being made, tracks failed or not
    # recorded, albums that cannot be read. One line each; empty when all is well.
    creation: tuple[str, ...] = ()
    # How far into the track playback is, and its length. None when nothing plays
    # and while the player has not said: it is down, or is still opening the file.
    position: PlaybackPosition | None = None
    # How the kind of program that plays is played; music's when nothing plays.
    settings: PlaybackSettings = field(default_factory=PlaybackSettings)
    # Why a restart may change how programs are played: the settings of some kind are
    # not saved, or not read yet. None when they are, as nearly always.
    settings_warning: str | None = None
    # True while next would move to another track.
    has_next: bool = False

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

        ``name`` is the playback's handle, which finds the album; ``now_playing`` is the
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
        under the cursor; that is not playing. A track that left the album while
        it was loaded still is.
        """
        has_part = self.now_playing is not None or self.unlisted
        return self.mode is Mode.PLAYING and has_part

    @property
    def can_skip(self) -> bool:
        """Return whether there is a track to move back or forward in.

        There is none while the player is away, nor in a track that cannot be played.
        """
        fault = self.playback_error
        heard = fault is None or not (
            fault.kind.is_silent or fault.kind is _TRACK_ERROR
        )
        return self.is_playing and heard

    @property
    def skip_refusal(self) -> str:
        """Return why a skip that was refused while something plays moved nothing."""
        fault = self.playback_error
        if fault is not None and fault.kind is _TRACK_ERROR:
            return "This track cannot be played; nothing moved."
        return "The audio player is not ready; nothing moved."

    def summary(self) -> str:
        """Return the human render of this status: a headline, then indented lines.

        The settings come first under the headline, with any warning about them, then
        the creation notes.

        Every surface that reports music state in prose -- the ``music`` MCP
        tool's ``status`` verb and ``vox music status`` -- prints this, so a
        caller who reads one is never told a different story by the other.
        """
        headline = "Nothing playing."
        if self.name is None and self.playback_error is not None:
            reason = self.playback_error.reason
            headline = f"{headline} The last track could not be played: {reason}"
        if self.name is not None:
            title = self.title or self.name.value
            headline = f"{title} [{self.format.label}] — {self._transport}"
        settings = " · ".join(self.settings.labels.values())
        warning = () if self.settings_warning is None else (self.settings_warning,)
        details = (settings, *warning, *self.creation)
        return "\n".join([headline, *(f"  {detail}" for detail in details)])

    @property
    def _transport(self) -> str:
        """Return the transport phrase: the place, and any fault."""
        fault = self.playback_error
        if fault is None:
            return self._place
        if fault.kind.is_silent:
            return f"stopped: {fault.reason}"
        if not self.paused or fault.kind is not _TRACK_ERROR:
            return f"{self._place}: {fault.reason}"
        # A pause holds the cursor on the bad track, so nothing moves by itself.
        bad = f"{self._place}: this track cannot be played ({fault.reason})"
        way_out = self._way_out()
        return bad if way_out is None else f"{bad}; {way_out}"

    @property
    def _place(self) -> str:
        """Return where playback is: track and time, off the album, or ``stopped``."""
        if self.now_playing is not None:
            track = self.now_playing.position(paused=self.paused)
        elif self.unlisted:
            verb = "paused on" if self.paused else "playing"
            track = f"{verb} a track no longer in the album"
        else:
            return "stopped"
        if self.position is None:
            return track
        return f"{track}, {self.position.clock(time.monotonic())}"

    # None: nothing leaves the track, or what would is not known.
    def _way_out(self) -> str | None:
        """Return what leaves a held track that cannot be played, if anything does.

        A resume with nowhere to move on to tries a lone track on repeat again, and
        otherwise ends the program. What a track off the album would move to is not
        known here.
        """
        now = self.now_playing
        if now is None:
            return None
        if ways := self._ways_on(now):
            named = " or ".join(", ".join(ways).rsplit(", ", 1))
            return f"{named} moves on"
        if self.call_held:
            return None
        return "resume tries it again" if self.has_next else "resume stops playback"

    def _ways_on(self, now: NowPlaying) -> list[str]:
        """Return the commands that go from *now* to another track.

        A resume cannot end the hold of a call. On shuffle, which track came before
        is not known here, so previous is not promised.
        """
        ways: list[str] = []
        if self.has_next and now.of > 1:
            ways = ["next"] if self.call_held else ["resume", "next"]
        if now.index > 1 and not self.settings.shuffle:
            ways.append("previous")
        return ways

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form -- the wire shape every client reads.

        An absent ``name``, ``title``, ``position`` or ``settings_warning`` is omitted,
        matching the codebase's omit-the-absent-optional convention; ``now_playing`` is
        an explicit ``null`` because a client branches on "playing vs not" every call.
        ``can_skip`` is worked out from the other fields, here and by who reads them.
        """
        return {
            "format": self.format.value,
            "mode": self.mode.value,
            "now_playing": None
            if self.now_playing is None
            else self.now_playing.to_dict(),
            "playback_error": None
            if self.playback_error is None
            else self.playback_error.to_dict(),
            "paused": self.paused,
            "call_held": self.call_held,
            "unlisted": self.unlisted,
            "creation": list(self.creation),
            "settings": self.settings.to_dict(),
            "has_next": self.has_next,
            "can_skip": self.can_skip,
            **self._present(),
        }

    def _present(self) -> dict[str, object]:
        """Return the fields of the wire form that are there only with a value."""
        optional = {
            "name": None if self.name is None else self.name.value,
            "title": self.title,
            "position": None if self.position is None else self.position.to_dict(),
            "settings_warning": self.settings_warning,
        }
        return {key: value for key, value in optional.items() if value is not None}

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a status from a wire object, raising on a malformed record.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(
            format=Format(obj.require_str("format")),
            mode=Mode(obj.require_str("mode")),
            name=cls._name_of(obj.opt_str("name")),
            now_playing=obj.opt_built("now_playing", NowPlaying.from_wire),
            playback_error=obj.opt_built("playback_error", PlaybackFault.from_wire),
            paused=obj.opt_bool("paused") or False,
            call_held=obj.opt_bool("call_held") or False,
            unlisted=obj.opt_bool("unlisted") or False,
            title=obj.opt_str("title"),
            creation=obj.opt_strings("creation"),
            position=obj.opt_built("position", PlaybackPosition.from_wire),
            settings=PlaybackSettings.from_wire(obj.require_object("settings")),
            settings_warning=obj.opt_str("settings_warning"),
            has_next=obj.require_bool("has_next"),
        )

    @staticmethod
    def _name_of(raw: str | None) -> ProgramName | None:
        """Return the Program name, or ``None`` for the idle daemon."""
        return None if raw is None else ProgramName(raw)

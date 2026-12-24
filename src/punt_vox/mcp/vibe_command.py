"""Ask voxd for a vibe change and, while music plays, hint at an album for the mood.

The ``vibe`` MCP tool is a thin adapter over :class:`VibeCommand`. The command
sends the change to the daemon, which owns the vibe, and -- reading the daemon's
Program status *read-only* -- enriches the reply with a :class:`MusicHint` when a
Program is playing. It never posts a music or switch signal: the hint is the
whole coupling, so the vibe/music layering stays clean (PL-MD-1).

The style the hint names comes from :class:`MusicPreference`, a session register
the music tools keep current on every playback change so a stale style never
names the wrong genre.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.program_gateway import ProgramGateway
from punt_vox.mcp.music_hint import MusicHint

if TYPE_CHECKING:
    # Annotation-only: the daemon Program types are named in signatures but never
    # constructed or type-tested here, so they carry no runtime dependency.
    from punt_vox.core.types.programs import CommandOutcome, ProgramStatus
    from punt_vox.core.types.programs.control import CatalogRead, SelectionRequest
    from punt_vox.core.vibe import VibeChange
    from punt_vox.mcp.vibe_ports import TraceLog, VibeSender

__all__ = ["MusicPreference", "VibeCommand", "VibeSession"]

_DAEMON_ERRORS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)


@final
class MusicPreference:
    """The genre playing now -- the style the vibe hint names.

    A session register held apart from the vibe cluster so a stale style never
    names the wrong genre: every playback change updates it. A replay adopts
    the selection's style (or clears for a style-less union radio) and a stop
    clears it; starting a creation plays nothing and leaves it alone.

    It owns the session's vibe-trace sink: every playback change and every
    vibe set is proved by one line there.
    """

    __slots__ = ("_style", "_trace")

    _style: str | None
    _trace: TraceLog

    def __new__(cls, trace: TraceLog, style: str | None = None) -> Self:
        """Create a music preference that proves its changes in *trace*."""
        self = super().__new__(cls)
        self._style = style
        self._trace = trace
        return self

    def vibe_set(self, line: str, fault: str | None) -> None:
        """Trace a vibe set: *line* plus the style playing, after any status *fault*.

        *fault* is why the daemon's status could not be read; ``None`` when it
        was, which is the contract. The style named is the one this register
        holds, the genre a hint would name.
        """
        if fault is not None:
            self._trace.record(f"vibe set: status unavailable, no hint: {fault}")
        self._trace.record(f"{line} style={self._style or '-'}")

    @property
    def style(self) -> str | None:
        """Return the current music style, or ``None`` when off or style-less."""
        return self._style

    def selected(self, style: str | None) -> None:
        """Record a ``music play``: adopt the selection's style, else clear it."""
        self._style = style

    def stopped(self) -> None:
        """Record a ``music off``: no style is playing."""
        self._style = None

    def confirm_started(
        self, outcome: CommandOutcome, style: str | None, vibe: str | None
    ) -> None:
        """Log an applied creation; the playing style is left as it is.

        ``music on`` starts a creation and plays nothing, so the genre that
        plays -- the one a vibe hint names -- does not change. Only ``play``
        and ``stop`` move the register; the trace names the style still
        playing so the log shows the hint's genre did not move.
        """
        if outcome.applied:
            self._record("music on", style=style, vibe=vibe, playing=self._style)

    def confirm_selected(
        self, outcome: CommandOutcome, request: SelectionRequest, catalog: CatalogRead
    ) -> None:
        """Adopt an applied replay's genre and log the proof; ignore a rejected one.

        *request* reads *catalog* only when it does not name its own style. A
        lookup fault clears the style -- another album may now be playing, and an
        unknown genre must suppress the vibe hint rather than name a stale one
        -- traces ``style=unknown``, and re-raises so the caller can report that
        no hint will follow without failing a replay the daemon already applied.
        """
        if not outcome.applied:
            return
        try:
            self.selected(request.resolved_style(catalog))
        except _DAEMON_ERRORS as exc:
            self._style = None
            self._trace.record(f"music play style=unknown fault={exc}")
            raise
        self._record(
            "music play", style=self._style, vibe=request.vibe, name=request.name
        )

    def _record(self, event: str, **fields: str | None) -> None:
        """Trace *event* with its ``key=value`` fields, an absent value as ``-``."""
        pairs = (f"{key}={value or '-'}" for key, value in fields.items())
        self._trace.record(" ".join((event, *pairs)))

    def confirm_stopped(self, outcome: CommandOutcome) -> None:
        """Clear the style and log the proof only when the daemon applied the stop."""
        if not outcome.applied:
            return
        self._style = None
        self._trace.record("music off")


class VibeSession(Protocol):
    """What :class:`VibeCommand` reads from the session once a change has landed.

    A structural interface (PY-TS-6) so the command never imports the concrete
    ``SessionConfig`` that lives in the presentation layer -- the dependency arrow
    keeps pointing inward.
    """

    @property
    def vibe(self) -> str | None:
        """Return the current mood, or ``None`` when it is cleared."""
        ...

    @property
    def vibe_mode(self) -> str:
        """Return the vibe detection mode ('auto', 'manual', or 'off')."""
        ...


@final
class VibeCommand:
    """Send a vibe change to the daemon and enrich the reply with a music hint."""

    __slots__ = ("_gateway", "_pref", "_sender", "_session")

    _session: VibeSession
    _gateway: ProgramGateway
    _sender: VibeSender
    _pref: MusicPreference

    def __new__(
        cls,
        session: VibeSession,
        gateway: ProgramGateway,
        sender: VibeSender,
        pref: MusicPreference,
    ) -> Self:
        """Create a vibe command that sends through *sender*, traces via *pref*."""
        self = super().__new__(cls)
        self._session = session
        self._gateway = gateway
        self._sender = sender
        self._pref = pref
        return self

    def apply(self, change: VibeChange) -> str:
        """Return the JSON reply for *change*: updates plus an optional hint.

        A refusal is an ``error``. A change held until voxd is back has written
        nothing yet: its updates are empty, a ``warning`` says so, and no hint or
        trace claims the mood is set.
        """
        reply = self._sender.send_vibe(change)
        written = reply.written()
        payload: dict[str, object] = (
            {"vibe": written} if reply.error is None else {"error": reply.error}
        )
        if written:
            self._enrich_with_music(payload, self._session.vibe)
        if reply.warning is not None:
            payload["warning"] = reply.warning
        return json.dumps(payload)

    def _enrich_with_music(
        self,
        payload: dict[str, object],
        vibe: str | None,  # None: the mood is cleared.
    ) -> None:
        """Hint at an album for *vibe* when a Program plays; always trace the change.

        Reading the status is read-only observation -- never a control signal. A
        daemon that is down fails safe to "no hint": the mood still persisted, and
        a Program retune is never a side effect of setting the session mood.
        """
        fault = None  # Why the status read failed; None when it succeeded.
        try:
            status: ProgramStatus | None = self._gateway.status()
        except _DAEMON_ERRORS as exc:
            status, fault = None, str(exc)
        style = self._pref.style
        hint = None if status is None else MusicHint.for_status(status, vibe, style)
        if hint is not None:
            payload |= {"music": hint.music_state(), "music_hint": hint.directive}
        # music_playing is a truthful tri-state: "unknown" when the status read
        # failed (never a false "false" masking a daemon outage as music-off), else
        # the audible gate; hint_emitted stays false unless a known style is playing.
        music_playing = "unknown" if status is None else str(status.is_playing).lower()
        self._pref.vibe_set(
            f"vibe set mood={vibe or '-'} "
            f"mode={self._session.vibe_mode} music_playing={music_playing} "
            f"hint_emitted={str(hint is not None).lower()}",
            fault,
        )

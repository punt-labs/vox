"""The playback loop -- play the current Part, auto-advance, race controls.

``ProgramLoop`` owns the mpv player and nothing else: it waits for mpv to be
ready, loads the part of ``source.cue``, and when the part ends asks the
:class:`Transport` to move on (never mutating the source directly) so the single
:class:`ControlChannel` writer advances the cursor or goes idle after the last
part, then plays what the source holds. It never makes a track and never reads
creation. A step, a switch or a stop interrupts the current part at once (the
channel's ``interrupt`` event).

The blocking point is the mpv-``ready`` gate (:meth:`Player.await_ready`), the
loop's single wait step. On the synthetic ``crashed`` reason the loop does not
advance: it waits for mpv to come back and replays the **current** part,
honouring the paused flag. The explicit ``is_paused`` guard at the advance
decision stays: an ``eof`` mpv buffered in the instant before a pause must not
advance the cursor. A part that cannot play does not advance a paused album
either: the loop records the fault, leaves the file alone and waits for a
resume, a step, a switch or a stop.

A ``loadfile`` that mpv will not accept -- a wedged connection (timeout) or a
crash mid-send (``ConnectionError``) -- is recorded observably and followed by a
bounded backoff, so a persistent fault cannot spin the loop hot; the process-level
mpv fault the supervisor raises is the authoritative surface.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.daemon.programs.interrupt_race import InterruptRace

if TYPE_CHECKING:
    from punt_vox.daemon.programs.control_channel import ControlChannel
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_health import PlaybackHealth
    from punt_vox.daemon.programs.playback_source import Cue
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.sleeper import Sleeper
    from punt_vox.daemon.programs.suspension import PlaybackSuspension
    from punt_vox.daemon.programs.track_end import TrackEnd
    from punt_vox.daemon.programs.transport import Transport

__all__ = ["ProgramLoop"]

logger = logging.getLogger(__name__)

_LOAD_BACKOFF_SECONDS = 2.0
"""Bounded pause before retrying a load mpv would not accept (no CPU spin)."""

_BAD_FILE: Final = "the track's file could not be played"
"""The reason shown when mpv ends a part with ``error``; the log has mpv's own."""


@final
class ProgramLoop:
    """Play the source's current cue over mpv and advance when the part ends."""

    __slots__ = (
        "_channel",
        "_health",
        "_player",
        "_race",
        "_sleeper",
        "_suspension",
        "_transport",
    )
    _channel: ControlChannel
    _player: Player
    _race: InterruptRace
    _sleeper: Sleeper
    _health: PlaybackHealth
    _suspension: PlaybackSuspension
    _transport: Transport

    def __new__(
        cls,
        channel: ControlChannel,
        player: Player,
        sleeper: Sleeper,
        health: PlaybackHealth,
        transport: Transport,
    ) -> Self:
        """Create a program loop."""
        self = super().__new__(cls)
        self._channel = channel
        self._player = player
        self._race = InterruptRace(channel.interrupt)
        self._sleeper = sleeper
        self._health = health
        self._suspension = transport.suspension
        self._transport = transport
        return self

    async def run(self) -> None:
        """Run the loop for the lifetime of the daemon.

        The top-level guard is the last line of defence: an unexpected error in
        one step (a raising player, a bug) is logged at ERROR and the loop
        continues, so playback never stops on a silent task death.
        """
        while True:
            try:
                await self._step()
            except Exception:
                logger.exception("playback loop: unexpected error in a step")

    async def _step(self) -> None:
        """Play the current Part, or idle mpv and wait for one to become playable.

        The cursor is read fresh each step, so a ``prev``/``next`` that moved it
        (while paused or between parts) plays the newly-cursored Part. When
        nothing is playable -- idle, or a selection whose tracks are gone --
        the loop stops mpv (returning it to idle) and blocks on
        ``channel.changed``. A fault of the program before is over then; one that
        ended it is kept by the active context.
        """
        cue = self._channel.source.cue
        if cue is not None:
            await self._play(cue)
            return
        self._player.stop()
        self._health.clear()
        await self._wait_for_playable()

    async def _wait_for_playable(self) -> None:
        """Block until a Part becomes playable (a ``play`` switches to one)."""
        self._channel.changed.clear()
        if self._channel.source.cue is not None:
            return  # became available between the read and the clear
        await self._channel.changed.wait()

    async def _play(self, cue: Cue) -> None:
        """Wait for mpv, load the cue's part, settle its end, then act.

        The ready wait parks until mpv is up (startup or post-crash); the load
        is paused per the suspension flag. A cue replaced during that wait is not
        loaded: its part would sound for a moment. A load mpv will not accept
        becomes an observable fault plus a bounded backoff rather than a raise
        into ``run``'s guard, which would spin on the same unplayable target.
        The post-settle decision is ``_finish``.
        """
        target = cue.part
        self._channel.interrupt.clear()
        await self._player.await_ready()
        if self._channel.source.cue is not cue:
            return  # a step, a switch or a stop came while mpv was away
        # Read once: a pause landing during mpv's reply must not change what the
        # log says this load was given.
        paused = self._suspension.is_paused
        speed = self._transport.speed
        try:
            handle = await self._player.play(target, paused=paused, speed=speed)
        except OSError as exc:  # ConnectionError/TimeoutError are OSError subclasses
            await self._back_off_load(target, exc)
            return
        except ValueError as exc:
            await self._skip_refused(cue, exc)
            return
        self._health.clear()
        # The part's identity is namespaced ``<album>/<file>``. One line per load,
        # with the pause state: a paused load is loaded, not audible.
        logger.info(
            "track loaded: %s (part %d, paused=%s)",
            target.identity,
            target.index,
            paused,
        )
        end = await self._race.settle(handle)
        await self._finish(cue, end)

    async def _skip_refused(self, cue: Cue, exc: ValueError) -> None:
        """Skip a part whose file the player refused before ``loadfile``.

        The file is absent, unreadable, a symlink, or outside the album. It is
        handled like a bad file, so one poisoned part can neither open a file
        outside the album nor hot-spin the loop.
        """
        await self._skip_unplayable(cue, str(exc), exc)

    async def _skip_unplayable(
        self,
        cue: Cue,
        reason: str,
        cause: ValueError | None = None,  # None: mpv's own error is already logged
    ) -> None:
        """Record a part that cannot play, then advance past it once not paused.

        The player strips host paths from its reason, so it goes to status as
        given; the raw one rides *cause* to the log.
        A part the player refused before loadfile and one mpv reported as bad
        both come here. In the first case mpv still holds the part before it, which
        a resume would sound. Unloading also ends the position, so that a skip is
        refused. The pause is read after the backoff, so one that lands during it
        holds the cursor too.
        """
        self._player.stop()
        self._health.record(cue.part, reason, PlaybackFaultKind.TRACK_ERROR)
        logger.warning(
            "%r cannot be played: %s", cue.part.identity, reason, exc_info=cause
        )
        await self._back_off()
        while True:
            await self._hold_while_paused()
            await self._advance_after(cue)
            # A pause may have dropped the advance: hold again, since loading the
            # bad file would only fail again.
            if not (self._suspension.is_paused and self._channel.source.cue is cue):
                return

    async def _hold_while_paused(self) -> None:
        """Wait out a pause; a step, a switch or a stop ends the wait early."""
        while self._suspension.is_paused and not self._channel.interrupt.is_set():
            await self._race.wait_for(self._suspension.released.wait())

    async def _finish(self, cue: Cue, end: TrackEnd) -> None:
        """Act on how the part stopped: replay, hold, idle, or advance the cursor.

        A crash does not advance -- the next ``_step`` replays the current part
        once mpv is ready, honouring pause. A user interrupt does not advance --
        the next source decides. A bad file is recorded observably and skipped,
        and a pause holds that skip: reloading the file would only fail again. A
        clean end advances, except under a pause: an ``eof`` mpv buffered just
        before it must not, and the next ``_step`` reloads the current part paused.
        """
        if end.faulted:
            await self._skip_unplayable(cue, _BAD_FILE)
        elif not (end.leaves_cursor or self._suspension.is_paused):
            await self._advance_after(cue)

    async def _back_off_load(self, target: Part, exc: Exception) -> None:
        """Record a load mpv would not accept observably, then pause so it cannot spin.

        mpv may still hold the part before this one, which a resume would sound
        under this one's name, so it is unloaded first.
        The player strips host paths from the reason it raises (see
        :meth:`Player.play`), so it goes to status as given; the exception rides
        ``exc_info`` to the log.
        The supervisor's process-level fault is the authoritative surface -- this
        per-part note keeps the loop's own retry observable and bounded.
        """
        self._player.stop()
        reason = str(exc)
        self._health.record(
            target,
            f"mpv did not accept the load: {reason}",
            PlaybackFaultKind.PLAYER_UNAVAILABLE,
        )
        logger.error(
            "mpv load failed for %r; backing off %ss",
            target.identity,
            _LOAD_BACKOFF_SECONDS,
            exc_info=exc,
        )
        await self._back_off()

    async def _back_off(self) -> None:
        """Wait before the next load, so a run of failures cannot spin the loop.

        A step, a switch or a stop ends the wait at once: it chose something else.
        """
        await self._race.wait_for(self._sleeper.sleep(_LOAD_BACKOFF_SECONDS))

    async def _advance_after(self, cue: Cue) -> None:
        """After a natural part end, post the advance unless the cursor moved.

        If ``cue`` is still the source's current one, ask to move on from it
        and wait for the single writer; the loop then plays what the source holds.
        If a step, a switch or a restart already replaced the cue, the loop
        re-reads and plays the new one -- no advance. One applied after this check
        and before the Rotate is caught by the Rotate itself, and so is a pause:
        the cursor then stays, and the caller decides what to do with the part.
        """
        if self._channel.source.cue is cue:
            self._channel.changed.clear()
            self._transport.end_part(cue, self._health.fault_for(cue.part))
            await self._channel.changed.wait()

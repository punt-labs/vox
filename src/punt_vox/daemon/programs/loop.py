"""The playback loop -- play the current Part, auto-advance, race controls.

``ProgramLoop`` owns the mpv player and nothing else: it waits for mpv to be
ready, loads ``source.playing``, and when the part ends *posts a Rotate message*
(never mutating the source directly) so the single :class:`ControlChannel`
writer advances the cursor, then loads the new ``source.playing``. It never
makes a track and never reads creation. A skip, a step, a switch or a stop
interrupts the current part at once (the channel's ``interrupt`` event).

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
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.daemon.programs.interrupt_race import InterruptRace
from punt_vox.daemon.programs.playback_signal import Rotate

if TYPE_CHECKING:
    from punt_vox.daemon.programs.control_channel import ControlChannel
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_health import PlaybackHealth
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.sleeper import Sleeper
    from punt_vox.daemon.programs.suspension import PlaybackSuspension
    from punt_vox.daemon.programs.track_end import TrackEnd

__all__ = ["ProgramLoop"]

logger = logging.getLogger(__name__)

_LOAD_BACKOFF_SECONDS = 2.0
"""Bounded pause before retrying a load mpv would not accept (no CPU spin)."""


@final
class ProgramLoop:
    """Play ``source.playing`` over mpv and advance when the part ends."""

    __slots__ = (
        "_channel",
        "_health",
        "_player",
        "_race",
        "_sleeper",
        "_suspension",
    )
    _channel: ControlChannel
    _player: Player
    _race: InterruptRace
    _sleeper: Sleeper
    _health: PlaybackHealth
    _suspension: PlaybackSuspension

    def __new__(
        cls,
        channel: ControlChannel,
        player: Player,
        sleeper: Sleeper,
        health: PlaybackHealth,
        suspension: PlaybackSuspension,
    ) -> Self:
        """Create a program loop."""
        self = super().__new__(cls)
        self._channel = channel
        self._player = player
        self._race = InterruptRace(channel.interrupt)
        self._sleeper = sleeper
        self._health = health
        self._suspension = suspension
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
        ``channel.changed``.
        """
        target = self._channel.source.playing
        if target is not None:
            await self._play(target)
            return
        self._player.stop()
        await self._wait_for_playable()

    async def _wait_for_playable(self) -> None:
        """Block until a Part becomes playable (a ``play`` switches to one)."""
        self._channel.changed.clear()
        if self._channel.source.playing is not None:
            return  # became available between the read and the clear
        await self._channel.changed.wait()

    async def _play(self, target: Part) -> None:
        """Wait for mpv, load ``target``, settle its end, then act.

        The ready wait parks until mpv is up (startup or post-crash); the load
        is paused per the suspension flag. A load mpv will not accept
        becomes an observable fault plus a bounded backoff rather than a raise
        into ``run``'s guard, which would spin on the same unplayable target.
        The post-settle decision is ``_finish``.
        """
        self._channel.interrupt.clear()
        await self._player.await_ready()
        # Read once: a pause landing during mpv's reply must not change what the
        # log says this load was given.
        paused = self._suspension.is_paused
        try:
            handle = await self._player.play(target, paused=paused)
        except OSError as exc:  # ConnectionError/TimeoutError are OSError subclasses
            await self._back_off_load(target, exc)
            return
        except ValueError:
            # The player's containment gate refused the part path before loadfile
            # -- a hostile/corrupt manifest whose file field is a symlink or
            # escapes the album dir. Treat it exactly like a bad file: record it
            # observably and advance past it, so one poisoned part can neither
            # open a file outside the album nor hot-spin the loop. mpv still holds
            # the part before it, which a resume would sound, so unload that.
            self._player.stop()
            await self._skip_unplayable(target)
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
        await self._finish(target, end)

    async def _skip_unplayable(self, target: Part) -> None:
        """Record a part that cannot play, then advance past it once not paused.

        A part the player refused before loadfile and one mpv reported as bad
        both come here. The pause is read after the backoff, so one that lands
        during it holds the cursor too.
        """
        await self._note_error_fault(target)
        await self._hold_while_paused()
        await self._advance_after(target)

    async def _hold_while_paused(self) -> None:
        """Wait out a pause; a step, a switch or a stop ends the wait early."""
        while self._suspension.is_paused and not self._channel.interrupt.is_set():
            await self._race.wait_for(self._suspension.released)

    async def _finish(self, target: Part, end: TrackEnd) -> None:
        """Act on how the part stopped: replay, hold, idle, or advance the cursor.

        A crash does not advance -- the next ``_step`` replays the current part
        once mpv is ready, honouring pause. A user interrupt does not advance --
        the next source decides. A bad file is recorded observably and skipped,
        and a pause holds that skip: reloading the file would only fail again. A
        clean end advances, except under a pause: an ``eof`` mpv buffered just
        before it must not, and the next ``_step`` reloads the current part paused.
        """
        if end.faulted:
            await self._skip_unplayable(target)
        elif not (end.leaves_cursor or self._suspension.is_paused):
            await self._advance_after(target)

    async def _back_off_load(self, target: Part, exc: Exception) -> None:
        """Record a load mpv would not accept observably, then pause so it cannot spin.

        The player strips host paths from the reason it raises (see
        :meth:`Player.play`), so it goes to status as given; the exception rides
        ``exc_info`` to the log.
        The supervisor's process-level fault is the authoritative surface -- this
        per-part note keeps the loop's own retry observable and bounded.
        """
        reason = str(exc)
        self._health.record(
            target,
            f"mpv did not accept the load: {reason}",
            PlaybackFaultKind.PLAYER_UNAVAILABLE,
        )
        logger.error(
            "mpv load failed for part %s; backing off %ss",
            target.index,
            _LOAD_BACKOFF_SECONDS,
            exc_info=exc,
        )
        await self._sleeper.sleep(_LOAD_BACKOFF_SECONDS)

    async def _note_error_fault(self, target: Part) -> None:
        """Record a bad/corrupt part observably, then pause so it cannot spin.

        mpv reported the part could not be played (``end-file`` reason ``error``),
        so the loop advances past it; the backoff bounds the rate at which a
        wholly-corrupt pool would rotate.
        """
        self._health.record(
            target,
            "mpv could not play the part file",
            PlaybackFaultKind.TRACK_ERROR,
        )
        logger.warning("mpv reported a bad file for part %s", target.index)
        await self._sleeper.sleep(_LOAD_BACKOFF_SECONDS)

    async def _advance_after(self, target: Part) -> None:
        """After a natural part end, post the advance unless the cursor moved.

        If ``playing`` is still the part that just ended, post a Rotate and wait
        for the single writer to apply it; the loop then plays the advanced Part.
        If ``playing`` already changed (a step or a switch landed mid-part), the
        loop re-reads and plays that Part -- no advance. ``advances_on_end`` is
        false for idle and for a selection whose tracks are gone, so neither is
        rotated.
        """
        source = self._channel.source
        if source.playing == target and source.advances_on_end:
            self._channel.changed.clear()
            self._channel.post(Rotate())
            await self._channel.changed.wait()

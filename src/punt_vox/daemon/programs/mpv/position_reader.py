"""``PositionReader`` -- ask mpv how far into the loaded part playback is.

mpv is asked every few seconds, and at once when a part is loaded, on a pause, on a
resume and whenever mpv says that it began or stopped sounding, then once more soon
after. In between a reader carries the last answer forward with
:meth:`PlaybackPosition.at`. A skip is worked out here, and checked a little later.

The questions run in a task of their own, so no control waits for them. The rules are
``P1``--``P5`` of ``docs/vox-music-player-transport.tex``. The one that matters most is
that an answer belongs to the load it was asked for: every load, pause, resume and skip
makes a new :class:`_Load`, and an answer for any but the present one is dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.mpv_event import MpvCommand
from punt_vox.core.types.programs.playback_position import PlaybackPosition

if TYPE_CHECKING:
    from punt_vox.core.types.programs.mpv_event import MpvResponse
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.mpv.mpv_client import MpvClient
    from punt_vox.daemon.programs.part import Part

__all__ = ["PositionReader"]

logger = logging.getLogger(__name__)

_INTERVAL_SECONDS = 10.0
"""How long a reading is carried forward before mpv is asked again."""

_SETTLE_SECONDS = 1.0
"""How soon to ask again without a reading, or with none this long after a change.

Sound that has just begun may stall, and a reading taken before that is off by as
much until the next one.
"""

_SLOW_ANSWER_SECONDS = 0.25
"""The longest wait for an answer whose moment of measurement is still known."""

_END_MARGIN_MS = 1000
"""How far before the end a skip stops.

mpv ends a file as soon as the rest of it is in the buffer of the audio device, even
while it is paused, and the part would then start again from its beginning. The buffer
holds 0.2 seconds by default, and a device may ask for more.
"""

_MS_PER_SECOND = 1000


@final
@dataclass(frozen=True, slots=True, eq=False)
class _Load:
    """One stretch of playback, between two controls; equal only to itself."""

    part: Part
    client: MpvClient
    ask_from: float = 0.0  # before this moment mpv may answer for where it was

    # None is the documented "mpv holds no file" contract.
    async def measure(self) -> PlaybackPosition | None:
        """Return where mpv is in this part, or ``None`` if it has let go of it.

        Raises:
            OSError: If mpv is gone or does not answer in time.
            ValueError: If mpv has no position in this part yet, or the answer took
                so long that nobody knows when it was measured.
        """
        # mpv answers for the file before this one until it has let go of it. It holds
        # none from then until it opens this one, and after this one fails part way.
        if (await self._ask("playlist-playing-pos")).number() < 0:
            return None
        length = await self._ask("duration")
        speed = (await self._ask("speed")).number()
        is_idle = (await self._ask("core-idle")).flag()
        asked_at = time.monotonic()
        elapsed = (await self._ask("time-pos")).milliseconds()
        now = time.monotonic()
        if now - asked_at > _SLOW_ANSWER_SECONDS:
            msg = f"mpv took {now - asked_at:.2f}s to answer"
            raise ValueError(msg)
        return PlaybackPosition(
            elapsed_ms=elapsed,
            duration_ms=length.milliseconds() if length.ok else None,
            advancing=not is_idle,
            measured_at=now,
            speed=speed,
        )

    async def _ask(self, name: str) -> MpvResponse:
        return await self.client.request(MpvCommand.get_property(name))


@final
class PositionReader:
    """Hold the position in the loaded part, and keep it true."""

    __slots__ = (
        "_asked_at",
        "_changed_at",
        "_changes",
        "_interval",
        "_load",
        "_position",
        "_wake",
        "_watched",
    )
    _interval: float
    _asked_at: float  # when mpv was first asked for the last reading
    _changed_at: float  # the last pause, resume or reading unlike the one before
    _load: _Load | None  # None while mpv holds no part
    _position: PlaybackPosition | None  # None until the load has been measured
    _changes: ChangeSignal | None  # None until the service attaches its signal
    _watched: MpvClient | None  # the connection that wakes this reader
    _wake: asyncio.Event

    def __new__(cls, interval: float = _INTERVAL_SECONDS) -> Self:
        """Create a reader with no part, asking every *interval* seconds."""
        self = super().__new__(cls)
        self._interval = interval
        self._asked_at = 0.0
        self._changed_at = 0.0
        self._load = None
        self._position = None
        self._changes = None
        self._watched = None
        self._wake = asyncio.Event()
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when the position changes other than by the clock."""
        self._changes = changes

    # None is the documented "nothing is known" contract.
    def position_for(self, part: Part | None) -> PlaybackPosition | None:
        """Return the position in *part*, or ``None`` unless mpv has it loaded."""
        load = self._load
        if load is None or load.part != part or not load.client.is_ready:
            return None
        return self._position

    def follow(self, part: Part, client: MpvClient) -> None:
        """Measure *part* from now on: mpv has just taken it."""
        self._load = _Load(part, client)
        self._wake.set()

    def can_skip_on(self, client: MpvClient) -> bool:
        """Return whether the mpv behind *client* has the part open.

        It ignores a jump until then, and has a place to tell only from then on.
        """
        load = self._load
        return load is not None and load.client is client and self._position is not None

    def hold(self) -> None:
        """Stop the position where it is, for a pause just sent to mpv.

        An answer to a question asked before the pause would set it moving again,
        so the load is replaced and that answer dropped.
        """
        if self._position is not None:
            self._position = self._position.held(time.monotonic())
        self._begin_stretch()

    def release(self) -> None:
        """Ask mpv whether it sounds again, for a resume just sent to it.

        mpv says nothing if it had not yet acted on the pause. The position stands
        until it answers, and an answer from before the resume is dropped.
        """
        self._begin_stretch()

    def set_speed(self, speed: float) -> None:
        """Go on from here at *speed*, for a change of speed just sent to mpv.

        An answer from before the change is dropped.
        """
        position = self._position
        if position is None or position.speed == speed:
            return
        self._position = position.at_speed(speed, time.monotonic())
        self._begin_stretch()
        self._announce()

    # None is the documented "stay here, so that the part ends" contract.
    def skip(self, seconds: int) -> MpvCommand | None:
        """Move the position by *seconds* within the part; return the command for it.

        A skip forward from beyond the last place a skip can reach would go back, so
        it moves nothing. Where the length is not known, mpv works out the jump by
        itself. It is not asked for a moment: until it has made the jump
        it answers for where it was.
        """
        load, position = self._load, self._position
        if load is None or position is None or position.duration_ms is None:
            return MpvCommand.skip(seconds)
        now = time.monotonic()
        last = max(0, position.duration_ms - _END_MARGIN_MS)
        if seconds > 0 and position.at(now) >= last:
            return None
        moved = position.moved(seconds * _MS_PER_SECOND, last, now)
        self._load = replace(load, ask_from=now + _SETTLE_SECONDS)
        self._position = moved
        self._changed_at = now
        self._wake.set()
        self._announce()
        return MpvCommand.seek(moved.elapsed_ms / _MS_PER_SECOND)

    def forget(self) -> None:
        """Drop the part and its position: mpv is about to let go of it."""
        self._load = None
        self._clear()

    def _clear(self) -> None:
        """Show no position, and say so if there was one."""
        if self._position is not None:
            self._position = None
            self._announce()

    def _begin_stretch(self) -> None:
        """Drop the answers still to come; ask at once, and again a little later."""
        if self._load is None:
            return
        self._load = replace(self._load, ask_from=0.0)
        self._changed_at = time.monotonic()
        self._wake.set()

    async def run(self) -> None:
        """Keep the position true until cancelled."""
        while True:
            await self._wait()
            self._wake.clear()
            load = self._load
            if load is None or time.monotonic() < load.ask_from:
                continue
            try:
                await self._measure(load)
            except Exception:
                logger.exception("could not read the position; asking again later")

    async def _wait(self) -> None:
        """Wait until there is a reason to ask, or the last answer has grown old."""
        if self._load is None:
            await self._wake.wait()
            return
        delay = self._interval if self._is_settled else _SETTLE_SECONDS
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), delay)

    async def _measure(self, load: _Load) -> None:
        """Ask mpv about *load* and show the answer if it is still the present one."""
        try:
            if load.client is not self._watched:
                load.client.watch(self._wake.set)
                self._watched = load.client
            asked_at = time.monotonic()
            position = await load.measure()
        except (OSError, ValueError) as exc:  # a timeout and a lost mpv are OSErrors
            logger.debug("no position from mpv: %r", exc)
            return
        if load is self._load:
            self._asked_at = asked_at
            self._show(position)

    def _show(self, position: PlaybackPosition | None) -> None:
        """Hold *position*, and say so if a reader of the last one would be wrong."""
        if position is None:
            self._clear()
            return
        last, self._position = self._position, position
        if last is None or not last.runs_like(position):
            self._changed_at = position.measured_at
            self._announce()

    @property
    def _is_settled(self) -> bool:
        """Return whether the last reading was asked for well after the last change.

        An answer may arrive late and still tell how mpv was right after the change.
        """
        if self._position is None:
            return False
        return self._asked_at - self._changed_at >= _SETTLE_SECONDS

    def _announce(self) -> None:
        if self._changes is not None:
            self._changes.emit()

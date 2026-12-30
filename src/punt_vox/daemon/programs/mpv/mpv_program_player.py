"""``MpvProgramPlayer`` -- the loop-facing player over the mpv connection.

This is the :class:`~punt_vox.daemon.programs.player.Player` the playback loop
drives. It turns the loop's intents into IPC on whatever connection the
supervisor currently holds:

* :meth:`await_ready` is the loop's ``WaitReady`` -- it parks until mpv is up,
  at startup and after every crash, so a command is never issued into a
  not-ready client (I1).
* :meth:`play` issues the one ``loadfile`` (single-loadfile-ownership) and hands
  back a handle whose ended-future the reader resolves on ``end-file`` -- or, on
  a crash, with the synthetic ``crashed`` reason (I7). Whether the part loads
  paused is set on mpv's global ``pause`` property *before* the load, so a reload
  after a crash-while-paused stays paused (I6) without a per-file option.
* :meth:`pause`/:meth:`resume`/:meth:`stop` are fire-and-forget control commands.
  When mpv is not ready they are dropped -- the suspension flag still flips and
  the post-recovery reload honours it, so a crash mid-pause never wedges a caller.

Every load, pause and stop is also told to the :class:`PositionReader`, which then
knows which part an answer about the position belongs to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.mpv_event import MpvCommand
from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.regular_file import open_regular_file
from punt_vox.daemon.wire_text import SafeText

if TYPE_CHECKING:
    import asyncio

    from punt_vox.core.types.programs.mpv_event import EndFileReason, MpvResponse
    from punt_vox.daemon.programs.mpv.mpv_client import MpvClient
    from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
    from punt_vox.daemon.programs.mpv.position_reader import PositionReader
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.player_directory import PlayerDirectory

__all__ = ["MpvPlayHandle", "MpvProgramPlayer"]


@final
class MpvPlayHandle:
    """A single load: the ended-future the loop races against an interrupt."""

    __slots__ = ("_ended",)
    _ended: asyncio.Future[EndFileReason]

    def __new__(cls, ended: asyncio.Future[EndFileReason]) -> Self:
        """Create a mpv play handle."""
        self = super().__new__(cls)
        self._ended = ended
        return self

    async def ended(self) -> EndFileReason:
        """Await this load's end -- an ``end-file`` reason, or ``crashed`` (I7)."""
        return await self._ended


@final
class MpvProgramPlayer:
    """Drive the mpv connection for the playback loop (single-loadfile-owner)."""

    __slots__ = ("_directory", "_position", "_supervisor")
    _supervisor: MpvSupervisor
    _directory: PlayerDirectory
    _position: PositionReader

    def __new__(
        cls,
        supervisor: MpvSupervisor,
        directory: PlayerDirectory,
        position: PositionReader,
    ) -> Self:
        """Create a player that tells *position* what mpv is given."""
        self = super().__new__(cls)
        self._supervisor = supervisor
        self._directory = directory
        self._position = position
        return self

    async def await_ready(self) -> None:
        """Park until mpv is ready -- the loop's ``WaitReady`` step (I1)."""
        await self._supervisor.wait_ready()

    async def play(self, part: Part, *, paused: bool, speed: float) -> MpvPlayHandle:
        """Load ``part``, paused or not, at ``speed``, and return its handle.

        The ``pause`` and ``speed`` properties are set before the load so a reload
        after a crash or a prev/next stays paused (I6), and a new mpv, which starts
        at the normal speed, sounds none of the part at it. ``loadfile`` is
        awaited and its reply is checked: a command-level rejection (``error !=
        "success"``) emits no ``end-file``, so discarding the reply would wedge
        the loop on an ended-future that never resolves while ``status`` reports
        healthy. A rejection is raised as :class:`ConnectionError`, routing into
        the loop's ``_back_off_load`` (``PLAYER_UNAVAILABLE``) symmetric with a
        wedged (timeout) or crashed (lost) connection. A reply of ``success``
        confirms only that mpv queued the file, never that it decodes -- a bad
        file surfaces later as an ``end-file`` reason ``error``.

        The ended-future is armed *after* the load is acknowledged, never before:
        a prev/next issued near the previous part's natural end can leave an
        ``end-file`` eof in flight, and mpv emits it before the ``loadfile``
        reply on the one ordered socket. Arming after the reply means that stale
        eof resolves the prior load's future (harmlessly -- the loop has already
        abandoned it), not the freshly-loaded track's; arming before it would let
        the stale eof resolve the new track's future, and the loop would advance
        past a part it never heard play. mpv cannot end the new part before it
        starts, so no genuine end is missed in the window.

        Raises:
            ConnectionError: If mpv is not ready, rejects the load command or the
                connection fails. Its message has every host path stripped, so the
                loop may put it on the wire as given; the raw detail is its
                ``__cause__``.
            ValueError: If the part file is absent, not a regular file, or
                cannot be opened. The loop takes any of these as a fault of the
                part and skips it, even one that might pass, such as a shortage of
                file descriptors.
                Its message is stripped of host paths in the same way.
        """
        self._position.forget()
        client = self._require_client()
        path = self._part_path(part)
        state = (MpvCommand.set_speed(speed), MpvCommand.set_pause(paused=paused))
        response = await self._load(client, path, state)
        if not response.ok:
            # The raw reply rides the cause, which only the host-local log shows.
            raw = ConnectionError(f"mpv rejected loadfile: {response.error}")
            raise ConnectionError(SafeText.scrub(str(raw))) from raw
        handle = MpvPlayHandle(client.arm_ended())
        self._position.follow(part, client)
        return handle

    def pause(self) -> None:
        """Suspend playback in place (click-free); dropped when mpv is not ready."""
        self._send_control(MpvCommand.set_pause(paused=True))
        self._position.hold()

    def resume(self) -> None:
        """Continue playback from the exact position; dropped when not ready."""
        self._send_control(MpvCommand.set_pause(paused=False))
        self._position.release()

    def set_speed(self, speed: float) -> None:
        """Go on at *speed* with the same pitch; dropped when mpv is not ready."""
        self._send_control(MpvCommand.set_speed(speed))
        self._position.set_speed(speed)

    def skip(self, seconds: int) -> bool:
        """Move by *seconds* of the recording, back if negative.

        It stops at the start and just before the end of the part. Beyond that last
        place a skip forward does nothing, and the part ends by itself.

        Return False if mpv cannot be told, or does not have the part open: while it
        restarts, and for a moment after every load.
        """
        client = self._supervisor.current_client()
        if client is None or not self._position.can_skip_on(client):
            return False
        command = self._position.skip(seconds)
        return command is None or self._send_control(command)

    def stop(self) -> None:
        """Unload the current file, returning mpv to idle; dropped when not ready."""
        self._position.forget()
        self._send_control(MpvCommand.stop())

    def _part_path(self, part: Part) -> str:
        """Return the path of *part*'s file once it is safe and can be opened.

        A file the user linked into the album is played from where it is. One that
        is absent, or whose name is a path, is refused before ``loadfile``. The
        file is opened here because mpv would report one it may not read only as
        a bad file, without saying why. The open never waits, so a pipe swapped in
        after the check cannot stop the event loop.

        Raises:
            ValueError: If the file is refused or the host cannot open it. Its
                message has every host path stripped.
        """
        try:
            path = ContainmentRoot.part_file(self._directory.locate(part))
            with open_regular_file(path):
                return str(path)
        except OSError as exc:
            msg = f"the track's file cannot be opened: {exc.strerror or exc}"
            raise ValueError(SafeText.scrub(msg)) from exc
        except ValueError as exc:
            raise ValueError(SafeText.scrub(str(exc))) from exc

    @staticmethod
    async def _load(
        client: MpvClient, path: str, state: tuple[MpvCommand, ...]
    ) -> MpvResponse:
        """Send the commands of *state*, then ``loadfile``.

        Any ``OSError`` in talking to mpv is raised as ``ConnectionError`` with
        every host path stripped. ``TimeoutError()`` from a stuck mpv carries no
        message, and status must still say what went wrong, so its type stands in.
        """
        try:
            for command in state:
                client.write_command(command)
            return await client.request(MpvCommand.loadfile(path))
        except OSError as exc:
            reason = SafeText.scrub(str(exc) or type(exc).__name__)
            raise ConnectionError(reason) from exc

    def _require_client(self) -> MpvClient:
        """Return the ready connection, or raise so the loop backs off and retries."""
        client = self._supervisor.current_client()
        if client is None:
            msg = "mpv is not ready"
            raise ConnectionError(msg)
        return client

    def _send_control(self, command: MpvCommand) -> bool:
        """Fire a control command, and return whether mpv was there to take it (I1)."""
        client = self._supervisor.current_client()
        if client is None:
            return False
        try:
            client.write_command(command)
        except OSError:
            return False
        return True

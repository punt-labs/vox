"""Tests for :class:`MpvProgramPlayer` -- the loop-facing player over the client.

The player is the only ``loadfile`` issuer (single-loadfile-ownership). These
tests assert the commands it sends for play/pause/resume/stop against a recording
client: a paused load sets the global ``pause`` property before ``loadfile`` (I6 /
Fork B), and a control command issued while mpv is not ready is dropped (I1).
"""

from __future__ import annotations

import asyncio
import errno
import os
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, Protocol, Self, cast, final
from unittest.mock import Mock

import pytest

from punt_vox.core.types.programs.mpv_event import (
    EndFileReason,
    MpvArg,
    MpvCommand,
    MpvResponse,
)
from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.mpv import mpv_program_player
from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.part_location import PartLocation

from .conftest import run_beside_a_pipe

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.mpv.mpv_client import MpvClient
    from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
    from punt_vox.daemon.programs.mpv.position_reader import PositionReader
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.player_directory import PlayerDirectory

from punt_vox.daemon.programs.part import Part as _Part

_HOST_SOCKET = "/home/someone/private/mpv.sock"


class _LiveClient(Protocol):
    """The client surface the player drives -- the seam the doubles implement."""

    @property
    def is_ready(self) -> bool: ...

    def write_command(self, command: MpvCommand) -> None: ...

    async def request(self, command: MpvCommand) -> MpvResponse: ...

    def arm_ended(self) -> asyncio.Future[EndFileReason]: ...


@final
class _RecordingClient:
    """A live-client double recording every command the player issues."""

    __slots__ = ("_reply_error", "commands")
    commands: list[tuple[MpvArg, ...]]
    _reply_error: str

    def __new__(cls, reply_error: str = "success") -> Self:
        self = super().__new__(cls)
        self.commands = []
        self._reply_error = reply_error
        return self

    @property
    def is_ready(self) -> bool:
        return True

    def write_command(self, command: MpvCommand) -> None:
        self.commands.append(command.args)

    async def request(self, command: MpvCommand) -> MpvResponse:
        self.commands.append(command.args)
        return MpvResponse(request_id=1, error=self._reply_error)

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        return asyncio.get_running_loop().create_future()


@final
class _BrokenPipeClient:
    """A live-client double whose ``loadfile`` request fails in transport."""

    __slots__ = ()

    @property
    def is_ready(self) -> bool:
        return True

    def write_command(self, command: MpvCommand) -> None:
        return None

    async def request(self, command: MpvCommand) -> MpvResponse:
        msg = f"[Errno 32] Broken pipe: '{_HOST_SOCKET}'"
        raise BrokenPipeError(msg)

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        return asyncio.get_running_loop().create_future()


@final
class _StuckClient:
    """A live-client double whose ``loadfile`` request times out, wordless."""

    __slots__ = ()

    @property
    def is_ready(self) -> bool:
        return True

    def write_command(self, command: MpvCommand) -> None:
        return None

    async def request(self, command: MpvCommand) -> MpvResponse:
        raise TimeoutError

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        return asyncio.get_running_loop().create_future()


@final
class _StaleEofClient:
    """A live-client double where a stale ``end-file`` lands during the loadfile.

    Mirrors :class:`MpvClient`: ``arm_ended`` installs the current ended-future,
    and the reader resolves whichever future is armed. Here ``request`` resolves
    the armed future mid-loadfile, standing in for an in-flight ``end-file`` eof
    from the previous, still-loaded part. A correct player arms the new track's
    future only after the load is acknowledged, so the stale eof resolves the
    prior load's future, never the freshly-loaded track's.
    """

    __slots__ = ("_current",)
    # None until the first load arms a future -- genuinely absent, not a failure.
    _current: asyncio.Future[EndFileReason] | None

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._current = None
        return self

    @property
    def is_ready(self) -> bool:
        return True

    @property
    def current(self) -> asyncio.Future[EndFileReason] | None:
        """Return the currently-armed ended-future (the newest load's)."""
        return self._current

    def write_command(self, command: MpvCommand) -> None:
        return None

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        fut: asyncio.Future[EndFileReason] = asyncio.get_running_loop().create_future()
        self._current = fut
        return fut

    async def request(self, command: MpvCommand) -> MpvResponse:
        if self._current is not None and not self._current.done():
            self._current.set_result(EndFileReason.EOF)
        return MpvResponse(request_id=1, error="success")


@final
class _FakeSupervisor:
    """A supervisor double: hands out a client, or ``None`` when not ready."""

    __slots__ = ("_client",)
    _client: _LiveClient | None

    def __new__(cls, client: _LiveClient | None) -> Self:
        self = super().__new__(cls)
        self._client = client
        return self

    def current_client(self) -> _LiveClient | None:
        return self._client

    async def wait_ready(self) -> None:
        return None


@final
class _FakeDirectory:
    """A PlayerDirectory double locating every Part at one file."""

    __slots__ = ("_track",)
    _track: Path

    def __new__(cls, track: Path) -> Self:
        self = super().__new__(cls)
        self._track = track
        return self

    def locate(self, _part: Part) -> PartLocation:
        return PartLocation(self._track.parent, self._track.name)


@final
class _LocatedDirectory:
    """A PlayerDirectory double answering one given location."""

    __slots__ = ("_location",)
    _location: PartLocation

    def __new__(cls, location: PartLocation) -> Self:
        self = super().__new__(cls)
        self._location = location
        return self

    def locate(self, _part: Part) -> PartLocation:
        return self._location


@final
class _RefusingDirectory:
    """A PlayerDirectory double refusing a part with a host path in the reason."""

    __slots__ = ()

    def locate(self, _part: Part) -> PartLocation:
        msg = f"no part name '{_HOST_SOCKET}'"
        raise ValueError(msg)


@final
class _LostClient:
    """A live-client double whose connection is gone: every write raises."""

    __slots__ = ()

    @property
    def is_ready(self) -> bool:
        return True

    def write_command(self, command: MpvCommand) -> None:
        msg = "[Errno 32] Broken pipe"
        raise BrokenPipeError(msg)

    async def request(self, command: MpvCommand) -> MpvResponse:
        msg = "[Errno 32] Broken pipe"
        raise BrokenPipeError(msg)

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        return asyncio.get_running_loop().create_future()


@final
class _UnreadableDirectory:
    """A PlayerDirectory double whose path resolution fails on the host."""

    __slots__ = ()

    def locate(self, _part: Part) -> PartLocation:
        msg = f"[Errno 13] Permission denied: '{_HOST_SOCKET}'"
        raise PermissionError(msg)


@final
class _PositionLog:
    """Records what the player tells the position reader."""

    __slots__ = ("answer", "is_loaded", "told")
    told: list[str]
    answer: MpvCommand | None  # what a skip sends to mpv, if anything
    is_loaded: bool

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.told = []
        self.answer = None
        self.is_loaded = True
        return self

    def follow(self, part: Part, client: MpvClient) -> None:
        self.told.append(f"follow {part.identity}")

    def hold(self) -> None:
        self.told.append("hold")

    def release(self) -> None:
        self.told.append("release")

    def can_skip_on(self, client: MpvClient) -> bool:
        return self.is_loaded

    def skip(self, seconds: int) -> MpvCommand | None:
        self.told.append(f"skip {seconds}")
        return self.answer

    def forget(self) -> None:
        self.told.append("forget")


type _PlayerFactory = Callable[..., MpvProgramPlayer]


@pytest.fixture
def track(tmp_path: Path) -> Path:
    """Return a real regular file inside an album directory."""
    album = tmp_path / "album"
    album.mkdir()
    (album / "1.mp3").write_bytes(b"audio")
    return album / "1.mp3"


@pytest.fixture
def make_player(track: Path) -> _PlayerFactory:
    """Return a factory for a player whose directory locates ``track`` by default."""

    def build(
        client: _LiveClient | None,
        directory: object | None = None,  # PY-TS-14: None locates ``track``.
        position: _PositionLog | None = None,  # None: a reader nobody asks.
    ) -> MpvProgramPlayer:
        supervisor = cast("MpvSupervisor", _FakeSupervisor(client))
        located = cast("PlayerDirectory", directory or _FakeDirectory(track))
        reader = cast("PositionReader", position or _PositionLog())
        return MpvProgramPlayer(supervisor, located, reader)

    return build


def _part() -> Part:
    return _Part("id1", 1)


async def test_play_sets_the_speed_and_the_pause_then_loads(
    make_player: _PlayerFactory, track: Path
) -> None:
    client = _RecordingClient()
    await make_player(client).play(_part(), paused=False, speed=1.0)
    assert client.commands == [
        ("set_property", "speed", 1.0),
        ("set_property", "pause", False),
        ("loadfile", str(track), "replace"),
    ]


async def test_paused_play_sets_pause_true_before_loadfile(
    make_player: _PlayerFactory, track: Path
) -> None:
    # I6 / Fork B: a reload while paused sets the global pause property before the
    # load, so recovery (crash-while-paused, prev/next-while-paused) stays paused.
    client = _RecordingClient()
    await make_player(client).play(_part(), paused=True, speed=1.0)
    assert client.commands[1] == ("set_property", "pause", True)
    assert client.commands[2] == ("loadfile", str(track), "replace")


async def test_pause_resume_stop_issue_their_commands(
    make_player: _PlayerFactory,
) -> None:
    client = _RecordingClient()
    player = make_player(client)
    player.pause()
    player.resume()
    player.stop()
    assert client.commands == [
        ("set_property", "pause", True),
        ("set_property", "pause", False),
        ("stop",),
    ]


async def test_controls_are_dropped_when_not_ready(make_player: _PlayerFactory) -> None:
    # I1: no command is issued into a not-ready connection; the flag/recovery carry
    # the intent instead, so a crash mid-pause never wedges the caller.
    player = make_player(None)
    player.pause()
    player.resume()
    player.stop()  # nothing to assert but a client -- there is none, so no raise


async def test_play_when_not_ready_raises_so_the_loop_backs_off(
    make_player: _PlayerFactory,
) -> None:
    with pytest.raises(ConnectionError):
        await make_player(None).play(_part(), paused=False, speed=1.0)


async def test_rejected_loadfile_raises_so_the_loop_backs_off(
    make_player: _PlayerFactory,
) -> None:
    # A command-level rejection (error != "success") emits no end-file; discarding
    # the reply would wedge the loop forever while status reports healthy. The
    # player raises ConnectionError so the loop routes into _back_off_load.
    client = _RecordingClient(reply_error="unknown command")
    with pytest.raises(ConnectionError, match="mpv rejected loadfile: unknown command"):
        await make_player(client).play(_part(), paused=False, speed=1.0)


async def test_transport_failure_raises_without_the_host_path(
    make_player: _PlayerFactory,
) -> None:
    # The loop puts the error's text into status, which crosses the wire, so
    # the player strips every host path before raising.
    client = cast("_LiveClient", _BrokenPipeClient())
    with pytest.raises(ConnectionError) as caught:
        await make_player(client).play(_part(), paused=False, speed=1.0)
    assert "Broken pipe" in str(caught.value)
    assert _HOST_SOCKET not in str(caught.value)
    assert "/home/someone" not in str(caught.value)


async def test_unresolvable_part_raises_without_the_host_path(
    make_player: _PlayerFactory,
) -> None:
    # Resolving the part's file can fail on the host (permissions, a symlink
    # loop). That is a fault of the track, not of mpv, so it is a refusal.
    player = make_player(_RecordingClient(), _UnreadableDirectory())
    with pytest.raises(ValueError, match="cannot be opened") as caught:
        await player.play(_part(), paused=False, speed=1.0)
    assert "Permission denied" in str(caught.value)
    assert "/home/someone" not in str(caught.value)


async def test_a_file_without_read_permission_is_refused_before_loadfile(
    make_player: _PlayerFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Raised by hand: root may read any file, whatever its mode.
    def denied(path: Path) -> NoReturn:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(mpv_program_player, "open_regular_file", denied)
    client = _RecordingClient()
    with pytest.raises(ValueError, match="cannot be opened") as caught:
        await make_player(client).play(_part(), paused=False, speed=1.0)
    assert str(caught.value) == "the track's file cannot be opened: Permission denied"
    assert client.commands == []


async def test_a_refused_part_raises_without_the_host_path(
    make_player: _PlayerFactory,
) -> None:
    # The refusal's reason reaches status through the loop as well.
    player = make_player(_RecordingClient(), _RefusingDirectory())
    with pytest.raises(ValueError, match="no part name") as caught:
        await player.play(_part(), paused=False, speed=1.0)
    assert "/home/someone" not in str(caught.value)
    assert _HOST_SOCKET in str(caught.value.__cause__)


async def test_stop_on_a_lost_connection_does_not_raise(
    make_player: _PlayerFactory,
) -> None:
    make_player(cast("_LiveClient", _LostClient())).stop()


async def test_wordless_timeout_names_its_cause(make_player: _PlayerFactory) -> None:
    # TimeoutError() has no message; status must still say what went wrong.
    client = cast("_LiveClient", _StuckClient())
    with pytest.raises(ConnectionError, match=r"^TimeoutError$"):
        await make_player(client).play(_part(), paused=False, speed=1.0)


async def test_rejection_reason_raises_without_the_host_path(
    make_player: _PlayerFactory,
) -> None:
    client = _RecordingClient(reply_error=f"cannot open {_HOST_SOCKET}")
    with pytest.raises(ConnectionError) as caught:
        await make_player(client).play(_part(), paused=False, speed=1.0)
    assert str(caught.value) == "mpv rejected loadfile: cannot open <path>"
    # The raw reply rides the cause chain, which reaches only the host-local log.
    assert str(caught.value.__cause__) == (
        f"mpv rejected loadfile: cannot open {_HOST_SOCKET}"
    )


async def test_stale_eof_during_loadfile_does_not_finish_the_new_track(
    make_player: _PlayerFactory,
) -> None:
    # An end-file eof from the still-playing previous part can land while the new
    # track's loadfile is in flight. The player must arm the new track's future
    # only after the load is acknowledged, so the stale eof resolves the PRIOR
    # load's future, never the freshly-loaded track's -- otherwise the loop sees
    # the new part as already ended and skips past it after a next/prev near end.
    client = _StaleEofClient()
    previous = client.arm_ended()  # the previous part's still-armed future
    handle = await make_player(client).play(_part(), paused=False, speed=1.0)

    assert previous.done()  # the stale eof resolved the prior load, not the new one
    new_future = client.current
    assert new_future is not None
    assert new_future is not previous  # a fresh future was armed for the new track
    assert not new_future.done()  # the new track's future is untouched by the eof

    # The handle awaits exactly that fresh future -- the new track ends on its own.
    new_future.set_result(EndFileReason.ERROR)
    assert await asyncio.wait_for(handle.ended(), 1.0) is EndFileReason.ERROR


async def test_a_symlinked_part_plays_the_file_it_points_at(
    make_player: _PlayerFactory, tmp_path: Path
) -> None:
    # The user may link a track into an album folder; it is listed, so it plays.
    album = tmp_path / "linked"
    album.mkdir()
    (tmp_path / "outside.mp3").write_bytes(b"outside")
    (album / "1.mp3").symlink_to(tmp_path / "outside.mp3")
    client = _RecordingClient()
    player = make_player(client, _FakeDirectory(album / "1.mp3"))
    await player.play(_part(), paused=False, speed=1.0)
    assert client.commands[-1][:2] == ("loadfile", str(tmp_path / "outside.mp3"))


async def test_a_name_escaping_the_album_is_refused_before_loadfile(
    make_player: _PlayerFactory, tmp_path: Path
) -> None:
    (tmp_path / "x.mp3").write_bytes(b"outside")
    client = _RecordingClient()
    escaping = _LocatedDirectory(PartLocation(tmp_path / "album", "../x.mp3"))
    with pytest.raises(ValueError, match="part name"):
        await make_player(client, escaping).play(_part(), paused=False, speed=1.0)
    assert client.commands == []


def _swap_after_the_check(
    monkeypatch: pytest.MonkeyPatch, put_in_place: Callable[[Path], None]
) -> None:
    """Replace the part's file once the containment check has passed it."""
    check = ContainmentRoot.part_file

    def checked_then_swapped(location: PartLocation) -> Path:
        path = check(location)
        path.unlink()
        put_in_place(path)
        return path

    monkeypatch.setattr(
        ContainmentRoot, "part_file", staticmethod(checked_then_swapped)
    )


def test_a_pipe_swapped_in_after_the_check_is_refused_without_a_wait(
    make_player: _PlayerFactory, track: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _swap_after_the_check(monkeypatch, os.mkfifo)
    client = _RecordingClient()
    player = make_player(client)
    refusals: list[str] = []

    def play() -> None:
        try:
            asyncio.run(player.play(_part(), paused=False, speed=1.0))
        except ValueError as exc:
            refusals.append(str(exc))

    run_beside_a_pipe(play, track)
    assert refusals == ["the track's file cannot be opened: not a regular file"]
    assert client.commands == []


async def test_a_symlink_swapped_in_after_the_check_is_refused(
    make_player: _PlayerFactory,
    track: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"outside")
    _swap_after_the_check(monkeypatch, lambda path: path.symlink_to(outside))
    client = _RecordingClient()
    with pytest.raises(ValueError, match="the track's file cannot be opened"):
        await make_player(client).play(_part(), paused=False, speed=1.0)
    assert track.is_symlink()
    assert client.commands == []


async def test_a_loaded_part_is_followed_and_a_stop_forgets_it(
    make_player: _PlayerFactory,
) -> None:
    position = _PositionLog()
    player = make_player(_RecordingClient(), position=position)
    await player.play(_part(), paused=False, speed=1.0)
    player.pause()
    player.resume()
    player.stop()
    assert position.told == ["forget", "follow id1", "hold", "release", "forget"]


async def test_a_part_mpv_refuses_is_not_followed(make_player: _PlayerFactory) -> None:
    position = _PositionLog()
    player = make_player(_RecordingClient("invalid parameter"), position=position)
    with pytest.raises(ConnectionError):
        await player.play(_part(), paused=False, speed=1.0)
    assert position.told == ["forget"]


@pytest.mark.parametrize(
    ("answer", "sent"),
    [
        (MpvCommand.seek(50.5), [("seek", 50.5, "absolute+exact")]),
        (MpvCommand.skip(-10), [("seek", -10, "relative+exact")]),
        (None, []),  # the part is about to end
    ],
)
def test_a_skip_sends_what_the_position_answers(
    make_player: _PlayerFactory,
    answer: MpvCommand | None,
    sent: list[tuple[MpvArg, ...]],
) -> None:
    client = _RecordingClient()
    position = _PositionLog()
    position.answer = answer

    assert make_player(client, position=position).skip(-10)

    assert client.commands == sent
    assert position.told == ["skip -10"]


def test_a_skip_while_mpv_restarts_is_refused_and_moves_no_position(
    make_player: _PlayerFactory,
) -> None:
    position = _PositionLog()
    assert not make_player(None, position=position).skip(10)
    assert position.told == []


def test_a_skip_before_mpv_plays_the_part_is_refused(
    make_player: _PlayerFactory,
) -> None:
    client, position = _RecordingClient(), _PositionLog()
    position.is_loaded = False
    assert not make_player(client, position=position).skip(10)
    assert client.commands == []
    assert position.told == []


def test_a_skip_that_mpv_cannot_be_sent_is_refused(make_player: _PlayerFactory) -> None:
    client, position = Mock(), _PositionLog()
    client.write_command.side_effect = ConnectionError("mpv is gone")
    position.answer = MpvCommand.seek(50.5)
    assert not make_player(client, position=position).skip(10)

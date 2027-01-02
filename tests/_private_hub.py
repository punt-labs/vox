"""Lux's real Hub, private to one test, with the user's clicks in it.

The Hub runs in a process with a home of its own. Lux picks the socket of the Display
when its Hub is imported, so a Hub inside the test process could find the user's own.
"""

from __future__ import annotations

import asyncio
import json
import os
import select
import sys
import tempfile
import threading
from asyncio.subprocess import SubprocessStreamProtocol
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Self, final

from _waiting import until
from punt_lux.client import LuxClient
from punt_lux.client.end_server import EndServer
from punt_lux.client.frame import FrameAccessor
from punt_lux.client.hub_client import LuxHubClient
from punt_lux.client.request_server import RequestServer
from punt_lux.wire.model.messages.listen import CallbackFrame, ServerFrames
from punt_lux.wire.model.messages.relay_frames import RequestFrame
from punt_lux.wire.operations import SceneShown

from punt_vox.core.lux_common.live_window import LiveWindow

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping

    import pytest
    from punt_lux.client.request_server import RequestHandler
    from punt_lux.wire.model.client_identity import ClientIdentity
    from punt_lux.wire.model.frame_generation import FrameGeneration
    from punt_lux.wire.operations import Ok, OpError, RenderRequest
    from websockets.asyncio.client import ClientConnection

    from punt_vox.core.lux_common.live_window import AnsweredPush

__all__ = [
    "HERE",
    "THERE",
    "Held",
    "HeldAnswer",
    "HubView",
    "Outage",
    "PrivateHub",
    "closing",
    "end_servers",
    "frames_read",
    "handled",
]

# Two Rooms, named the way the Display names them.
HERE, THERE = "a" * 32, "b" * 32

_PROGRAM = Path(__file__).with_name("_private_hub_program.py")
_WITHIN_S = 30.0
# Shorter, so that the Hub says what it did not send before the test gives up on it.
_SENT_WITHIN_S = 20.0


@final
@dataclass(frozen=True, slots=True)
class HubView:
    """What the Hub holds: the menu entries, and the windows that are open."""

    entries: tuple[str, ...]
    rooms: tuple[str | None, ...]  # None: a window that opened in no Room
    launched: tuple[str, ...]  # each request so far that carried a click's launch
    contents: tuple[str, ...] = field(repr=False)  # each window's elements, as JSON


@final
class PrivateHub:
    """The running Hub, driven one action of the user at a time."""

    _process: asyncio.subprocess.Process
    _pipe: IO[bytes]  # the one ``_process.stdout`` reads

    def __new__(cls, process: asyncio.subprocess.Process, pipe: IO[bytes]) -> Self:
        self = super().__new__(cls)
        self._process, self._pipe = process, pipe
        return self

    @classmethod
    @asynccontextmanager
    async def running(
        cls, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncGenerator[PrivateHub]:
        """Serve a Hub from a new home, which the clients of this test then find."""
        # Lux refuses a home under a folder that others can write to, and the
        # checkout that holds ``tmp_path`` may be one.
        with tempfile.TemporaryDirectory(prefix="vox-lux-", dir="/tmp") as home:
            # What ``create_subprocess_exec`` does, which keeps the pipe to itself.
            loop = asyncio.get_running_loop()
            transport, protocol = await loop.subprocess_exec(
                lambda: SubprocessStreamProtocol(limit=2**16, loop=loop),
                *(sys.executable, "-P", str(_PROGRAM)),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=None,
                cwd=home,
                env={
                    "HOME": home,
                    "PATH": os.defpath,
                    "LUX_SOCKET": f"{home}/display.sock",
                    "XDG_RUNTIME_DIR": home,
                },
            )
            process = asyncio.subprocess.Process(transport, protocol, loop)
            answers = transport.get_pipe_transport(1)
            assert answers is not None
            hub = cls(process, answers.get_extra_info("pipe"))
            try:
                port = await hub._line()
                Path(home, ".punt-labs", "lux", "hub.port").write_text(port)
                monkeypatch.setenv("HOME", home)
                yield hub
            finally:
                if process.returncode is None:
                    process.kill()
                await process.wait()

    async def click(self, entry: str, room: str) -> None:
        """Click ``entry`` in the menu of ``room``, once it is there."""
        await self.until(lambda view: entry in view.entries)
        await self._ask(do="click", entry=entry, room=room)

    async def press(self, element: str, kind: str, value: object) -> None:
        """Use a control inside the one open window."""
        await self._ask(do="press", element=element, kind=kind, value=value)

    async def close(self) -> None:
        """Click the close button of the one open window."""
        await self._ask(do="close")

    async def clear(self) -> None:
        """Take every window away without asking vox, as clearing the display does."""
        await self._ask(do="clear")

    async def look(self) -> HubView:
        """Return what the Hub holds now."""
        return await self._ask(do="look")

    async def opened_in(self, room: str) -> None:
        """Wait until the one open window is one that opened in ``room``."""
        await self.until(lambda view: view.rooms == (room,))

    async def until(self, holds: Callable[[HubView], bool]) -> HubView:
        """Return the first view for which ``holds`` is true."""
        view = await self.look()
        limit = asyncio.timeout(_WITHIN_S)
        try:
            async with limit:
                while not holds(view):
                    await asyncio.sleep(0.02)
                    view = await self.look()
        except TimeoutError:
            if not limit.expired():  # it came from inside the wait
                raise
            msg = f"waited {_WITHIN_S:g} seconds in vain; the Hub holds {view}"
            raise AssertionError(msg) from None
        return view

    async def at_once(self, *actions: dict[str, str]) -> None:
        """Do ``actions`` while vox's loop is stopped, so it finds them all waiting.

        The Hub answers once all are on vox's socket. The pipe its answer comes through
        can be read from then on, or from when the Hub ended, which ``_answer`` tells.
        ``frames_read`` tells whether vox found them together.
        """
        self._tell({"do": "together", "actions": actions, "within_s": _SENT_WITHIN_S})
        if not self._pipe.closed:  # it is closed once the loop saw the Hub end
            readable, _, _ = select.select([self._pipe], [], [], _WITHIN_S)
            msg = f"the Hub did not answer {actions} within {_WITHIN_S:g} seconds"
            assert readable, msg
        await self._answer()

    async def _ask(self, **request: object) -> HubView:
        self._tell(request)
        return await self._answer()

    def _tell(self, request: Mapping[str, object]) -> None:
        """Write one line to the Hub's process, without giving up the loop."""
        assert self._process.stdin is not None
        self._process.stdin.write(f"{json.dumps(request)}\n".encode())

    async def _answer(self) -> HubView:
        answer = json.loads(await self._line())
        return HubView(**{held: tuple(items) for held, items in answer.items()})

    async def _line(self) -> str:
        """Return the next line the Hub's process writes."""
        assert self._process.stdout is not None
        async with asyncio.timeout(_WITHIN_S):
            line = await self._process.stdout.readline()
        assert line, "the private Hub ended; its error is in the captured output"
        return line.decode().strip()


@final
class Held:
    """Keeps one step of vox's answer to a close waiting until ``may_go`` is set."""

    begun: asyncio.Event
    may_go: asyncio.Event
    done: asyncio.Event
    _failure: BaseException | None  # None: the step has not failed

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.begun, self.may_go = asyncio.Event(), asyncio.Event()
        self.done = asyncio.Event()
        self._failure = None
        return self

    @classmethod
    def removal(cls, monkeypatch: pytest.MonkeyPatch) -> Self:
        """Hold the removal: vox knows of the close, and the Hub has the window."""
        self = cls()
        remove = FrameAccessor.remove

        async def held(frames: FrameAccessor, frame_id: str) -> Ok | OpError:
            async with self._holding():
                return await remove(frames, frame_id)

        monkeypatch.setattr(FrameAccessor, "remove", held)
        return self

    @classmethod
    def news(cls, monkeypatch: pytest.MonkeyPatch) -> Self:
        """Hold the news of the close, which vox then does not know of.

        The step is the one inside ``serve``, which would turn a refusal into an
        answer to the Hub and end well.
        """
        self = cls()
        invoke = RequestServer._invoke

        async def held(
            handler: RequestHandler, frame: RequestFrame
        ) -> Mapping[str, object]:
            async with self._holding():
                return await invoke(handler, frame)

        monkeypatch.setattr(RequestServer, "_invoke", staticmethod(held))
        return self

    async def finish(self) -> None:
        """Let the step go on, wait for its end, and raise what it raised."""
        self.may_go.set()
        await until(self.done.is_set)
        if self._failure is not None:
            raise self._failure

    @asynccontextmanager
    async def _holding(self) -> AsyncGenerator[None]:
        self.begun.set()
        try:
            await self.may_go.wait()
            yield
        except BaseException as failure:
            self._failure = failure
            raise
        finally:
            self.done.set()


def frames_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Return a list that gets each close and click as it is read from the socket.

    Lux's client may serve a click later than it reads it. A close is followed by
    ``"turn"`` once the loop runs what was waiting for it. A click ahead of that turn
    was read in one go with the close, so both were buffered.
    """
    read: list[str] = []
    dispatch = LuxHubClient._dispatch

    async def dispatching(listener: LuxHubClient, raw: str | bytes) -> None:
        frame = ServerFrames.validate_json(raw)
        if isinstance(frame, CallbackFrame):
            read.append("click")
        elif isinstance(frame, RequestFrame):
            read.append("close")
            asyncio.get_running_loop().call_soon(read.append, "turn")
        await dispatch(listener, raw)

    monkeypatch.setattr(LuxHubClient, "_dispatch", dispatching)
    return read


@final
@dataclass(frozen=True, slots=True)
class HeldAnswer:
    """Keeps Lux's client from noting the answer to the first show until ``release``."""

    waiting: list[threading.Thread]  # the one thread that waits, once it does
    _may_go: threading.Event
    _expired: threading.Event

    @classmethod
    def of_first_show(cls, monkeypatch: pytest.MonkeyPatch) -> Self:
        """Hold the worker thread that sent the show; vox's loop goes on."""
        self = cls([], threading.Event(), threading.Event())
        note = EndServer.note_shown

        def noting(ends: EndServer, request: object, result: object) -> None:
            if isinstance(result, SceneShown) and not self.waiting:
                self.waiting.append(threading.current_thread())
                if not self._may_go.wait(_WITHIN_S):
                    self._expired.set()
            note(ends, request, result)

        monkeypatch.setattr(EndServer, "note_shown", noting)
        return self

    async def begun(self) -> None:
        """Wait until the answer is held, which is later than the Hub has the window."""
        await until(lambda: bool(self.waiting))
        assert self.waiting != [threading.current_thread()]

    def release(self) -> None:
        """Let the answer go on, and fail if no hold began or it ended by itself.

        vox would take an error raised in the worker thread for a failed push, so
        the test has to raise it.
        """
        has_begun = bool(self.waiting)
        self._may_go.set()
        assert has_begun, "the release came before the hold began"
        msg = f"the hold expired after {_WITHIN_S:g} seconds, before its release"
        assert not self._expired.is_set(), msg


@final
class Outage:
    """Keeps vox's listener off the Hub, from ``begin`` until ``over`` is set."""

    over: asyncio.Event
    owed: asyncio.Event  # set once vox starts on an end the Hub kept for it
    _ended: asyncio.Event
    _connections: list[ClientConnection]
    _failure: BaseException | None  # None: no session has failed

    def __new__(cls, monkeypatch: pytest.MonkeyPatch) -> Self:
        self = super().__new__(cls)
        self.over, self.owed = asyncio.Event(), asyncio.Event()
        self._ended = asyncio.Event()
        self._connections = []
        self._failure = None
        run, handle = LuxHubClient._run_session, EndServer.handle

        async def running(listener: LuxHubClient, connection: ClientConnection) -> None:
            self._connections.append(connection)
            try:
                await run(listener, connection)
            except BaseException as failure:
                self._failure = failure
                raise
            finally:
                self._ended.set()
            await self.over.wait()

        async def handling(
            ends: EndServer, frame_id: str, generation: FrameGeneration
        ) -> bool:
            self.owed.set()
            return await handle(ends, frame_id, generation)

        monkeypatch.setattr(LuxHubClient, "_run_session", running)
        monkeypatch.setattr(EndServer, "handle", handling)
        return self

    async def begin(self) -> None:
        """End the one connection, wait for its session, and raise what that raised."""
        if self._failure is None:
            (connection,) = self._connections
            await connection.close()
            await until(self._ended.is_set)
        if self._failure is not None:
            raise self._failure


def handled(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Return a list that gets each close and click as vox's window takes it."""
    taken: list[str] = []
    install, close = LiveWindow.install, LiveWindow.close

    async def installing(
        window: LiveWindow, client: LuxClient, request: RenderRequest
    ) -> AnsweredPush:
        taken.append("click")
        return await install(window, client, request)

    async def closing(
        window: LiveWindow, connect: Callable[[], LuxClient], frame_id: str
    ) -> Ok | OpError:
        taken.append("close")
        return await close(window, connect, frame_id)

    monkeypatch.setattr(LiveWindow, "install", installing)
    monkeypatch.setattr(LiveWindow, "close", closing)
    return taken


def end_servers(monkeypatch: pytest.MonkeyPatch) -> list[EndServer | None]:
    """Return a list that gets the end server of every Lux client built from now on."""
    built: list[EndServer | None] = []
    build = LuxClient.for_identity

    def for_identity(
        identity: ClientIdentity, *, ends: EndServer | None = None
    ) -> LuxClient:
        built.append(ends)
        return build(identity, ends=ends)

    monkeypatch.setattr(LuxClient, "for_identity", for_identity)
    return built


def closing(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Return an event that is set once Lux's listener would lose a cancel.

    It then cleans up after a connection that ended, and stays there until the cancel.
    """
    renew_loop, begun = LuxHubClient._renew_loop, asyncio.Event()

    async def renew(listener: LuxHubClient, connection: ClientConnection) -> None:
        try:
            await renew_loop(listener, connection)
        finally:
            if not begun.is_set():
                begun.set()
                await asyncio.Event().wait()

    monkeypatch.setattr(LuxHubClient, "_renew_loop", renew)
    return begun

"""A window over the real service, with a stand-in only for the audio process.

The service, its loop, the control channel, the player and the view are real, and a
click goes in where Lux delivers it.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from programs._mpv_fakes import FakePlayer
from programs.conftest import (
    FakeSleeper,
    QuietProducer,
    make_creations,
    seed_album,
)

from punt_vox.daemon.music_player.music_event_receiver import MusicEventReceiver
from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.playback_health import FaultSlot
from punt_vox.daemon.programs.service import ProgramService

from . import design

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from pathlib import Path

    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.music_player.ports import SceneWithLook
    from punt_vox.daemon.music_player.wire import MusicTab
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_engine import PlaybackEngine
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory

__all__ = ["ScriptedEngine", "Window", "playing", "settled", "until"]


@final
class Window:
    """What the user would see: the last scene that was handed to Lux."""

    __slots__ = ("_receiver", "_scene")
    _receiver: MusicEventReceiver | None  # None until voxd listens for clicks
    _scene: RenderRequest | None  # None until the first render

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._receiver = None
        self._scene = None
        return self

    def submit(self, scene: SceneWithLook) -> None:
        self._scene = scene(WindowLook())

    def reinstall(self, scene: SceneWithLook) -> None:
        self._scene = scene(WindowLook())

    def select_tab(self, tab: MusicTab) -> None: ...

    @property
    def is_watched(self) -> bool:
        return True

    def reconnected(self) -> None: ...

    def listen(self, receiver: MusicEventReceiver) -> None:
        """Send later clicks to ``receiver``, as Lux does after a subscription."""
        self._receiver = receiver

    def click(self, table: dict[str, object], key: str) -> None:
        """Click the row with ``key``, publishing what ``table`` says to."""
        (handler,) = cast("list[dict[str, list[str]]]", table["handlers"])
        assert self._receiver is not None
        for topic in handler["publish"]:
            self._receiver.receive(topic, {"row_ids": [key], "anchor": key})

    @property
    def status(self) -> object:
        """Return the words on the line under the tabs."""
        return self.element("music.status").get("content")

    @property
    def heading(self) -> tuple[object, object]:
        """Return the two lines at the top."""
        title = self.element("music.now.album").get("content")
        return title, self.element("music.now.position").get("content")

    @property
    def controls(self) -> list[object]:
        """Return the working controls of the track, from left to right."""
        return design.transport_controls(self._regions)

    def press(self, control: str) -> None:
        """Click ``control``, which has to be one that takes clicks now."""
        assert control in [region["id"] for region in self._regions]
        assert self._receiver is not None
        self._receiver.receive("music.control", {"value": control})

    @property
    def switches(self) -> list[object]:
        """Return what a click on shuffle, repeat or the speed would do now."""
        ids = [region["id"] for region in self._regions]
        return [control for control in ids if control not in self.controls]

    def speed(self) -> object:
        """Return the speed that is shown."""
        texts = design.commands(self.element("music.transport"))
        return [c["text"] for c in texts if c["cmd"] == "text"][-1]

    @property
    def _regions(self) -> list[dict[str, object]]:
        drawing = self.element("music.transport")
        return cast("list[dict[str, object]]", drawing.get("regions", []))

    def element(self, *ids: str) -> dict[str, object]:
        """Return the first element with one of ids, or an empty one."""
        if self._scene is None:
            return {}
        elements = design.inside(self._scene.elements)
        return next((e for e in elements if e.get("id") in ids), {})


@final
class ScriptedEngine:
    """An engine whose player and process fault the test drives."""

    __slots__ = ("faults", "speaker")
    faults: FaultSlot
    speaker: FakePlayer

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.faults = FaultSlot()
        self.speaker = FakePlayer()
        return self

    def player(self, directory: PlayerDirectory) -> Player:
        del directory
        return self.speaker

    @property
    def fault(self) -> PlaybackFault | None:
        return self.faults.fault

    # None: this engine never says where it is.
    def position_for(self, part: Part | None) -> None:
        return None

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        self.faults.attach_change_signal(changes)

    async def run(self) -> None:
        await asyncio.Event().wait()

    def begin_stop(self) -> None: ...


async def until(predicate: Callable[[], bool]) -> None:
    """Wait for the window or the engine to get there, and fail if it does not."""
    for _ in range(5000):
        if predicate():
            return
        await asyncio.sleep(0.001)
    pytest.fail("the window never got there")


async def settled() -> None:
    """Let the loop reach its wait for mpv, or the end of what it was told."""
    for _ in range(50):
        await asyncio.sleep(0)


@contextlib.asynccontextmanager
async def playing(
    root: Path, engine: PlaybackEngine
) -> AsyncGenerator[tuple[Window, ProgramService]]:
    """Run a daemon's playback of a three-track album, with the window over it."""
    seed_album(root, 1, 2, 3, name="Night Drive")
    service = ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        FakeSleeper(),
        engine,
    )
    service.catalog.follow(FilesystemProgramStore(root))
    window = Window()
    player = MusicPlayer(service, window)
    window.listen(MusicEventReceiver(service, player))
    service.changes.subscribe(player)
    jobs = [asyncio.ensure_future(job()) for job in service.lifetime_jobs()]
    try:
        service.replay_album(service.catalog_albums()[0].id)
        yield window, service
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        player.close()

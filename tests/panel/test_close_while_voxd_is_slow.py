"""The user closes the panel while voxd has not answered yet.

The runner, the service and the push are the real ones. voxd is a stand-in whose
answer the test holds back on an event, and Lux is one that records what reached it.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, cast, final

import pytest
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok

from panel.doubles import PANEL_LOGGER
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.session_settings import SettingsReply
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.panel.panel_guard import PanelGuard
from punt_vox.panel.panel_runner import PanelRunner
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.topics import PanelTopic

if TYPE_CHECKING:
    from collections.abc import Coroutine, Mapping
    from pathlib import Path

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest, SceneShown, UpdateRequest

    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.session_settings import SettingsRequest
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.voice_target import VoiceTarget

_OPENAI = {"value": PROVIDER_NAMES.index("openai") + 1}
_CONTINUOUS = {"value": 2}


@final
class _SlowVoxd:
    """A ``PanelDaemonClient`` that saves a change, then answers when released."""

    def __init__(self, store: ConfigStore) -> None:
        self._store = store
        self.saved: dict[str, str] = {}
        self.held = VoiceTriple("elevenlabs", "", "benno")
        self.is_slow = False
        self.is_down = False
        self.asked = asyncio.Event()
        self.gave_up = False  # nobody released it: the event loop was blocked
        self._loop = asyncio.get_running_loop()
        self._release = threading.Event()

    def answer(self) -> None:
        """Let every call held back so far, and every later one, finish."""
        self._release.set()

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if request.provider is not None and not self.is_down:
            self.saved["provider"] = request.provider
            self.held = VoiceTriple(request.provider, "tts-1", "alloy")
        self._wait()
        return VoiceSelection(self.held, SelectionResult.ok, False, "")

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        self.saved.update(request.change())
        self._store.write_fields(request.change())
        self._wait()
        return SettingsReply(notify=request.notify, speak=request.speak)

    def voices(self, provider: VoiceTarget) -> list[str]:
        return ["alloy"] if provider.provider == "openai" else ["benno"]

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        raise NotImplementedError

    def _wait(self) -> None:
        if self.is_slow:
            self._loop.call_soon_threadsafe(self.asked.set)
            # Finite, so that a failing test ends.
            self.gave_up = not self._release.wait(5)
        if self.is_down:
            raise VoxdConnectionError("voxd went away")


@final
class _Lux:
    """The scene and frame verbs of a ``LuxClient``, recording what arrived."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.shown: list[RenderRequest] = []
        self.is_down = False

    @property
    def scene(self) -> _Lux:
        return self

    @property
    def frame(self) -> _Lux:
        return self

    async def show(self, request: RenderRequest) -> SceneShown:
        self._arrived("show")
        self.shown.append(request)
        return cast("SceneShown", Ok())

    async def update(self, scene_id: str, request: UpdateRequest) -> SceneShown:
        self._arrived("update")
        return cast("SceneShown", Ok())

    async def remove(self, frame_id: str) -> Ok:
        self._arrived("remove")
        return Ok()

    def _arrived(self, call: str) -> None:
        if self.is_down:
            raise HubUnavailableError("luxd is not running")
        self.calls.append(call)


@final
class _Panel:
    """An open panel over a voxd that stops answering when told to."""

    def __init__(self, root: Path) -> None:
        store = ConfigStore(root)
        self.voxd = _SlowVoxd(store)
        self.lux = _Lux()
        service = VoxPanelService(self.voxd, store)
        guard = PanelGuard(service, self._client, PANEL_LOGGER)
        self.runner = PanelRunner(service, self._client, guard, PANEL_LOGGER)

    async def open(self) -> None:
        await self.runner.clicked()
        self.lux.calls.clear()

    async def start(self, work: Coroutine[object, object, None]) -> asyncio.Task[None]:
        """Start *work* and return once it is waiting for voxd."""
        self.voxd.is_slow = True
        task = asyncio.create_task(work)
        await asyncio.wait_for(self.voxd.asked.wait(), 5)
        return task

    async def close(self) -> None:
        """Click the close button; fail if the panel waits for voxd."""
        await asyncio.wait_for(self.runner.ended(PanelScene.FRAME_ID), 1)

    def _client(self) -> LuxClient:
        return cast("LuxClient", self.lux)


def _shown_value(request: RenderRequest, element_id: str) -> object:
    return next(e["selected"] for e in request.elements if e["id"] == element_id)


@pytest.fixture
async def panel(tmp_path: Path) -> _Panel:
    """Return an open panel with voxd answering."""
    opened = _Panel(tmp_path)
    await opened.open()
    return opened


_CHANGES = pytest.mark.parametrize(
    ("topic", "payload", "saved"),
    [
        (PanelTopic.PROVIDER, _OPENAI, {"provider": "openai"}),
        (PanelTopic.NOTIFY, _CONTINUOUS, {"notify": "c"}),
    ],
    ids=["provider", "notify"],
)


@_CHANGES
async def test_a_close_does_not_wait_for_a_change_and_the_change_is_saved(
    panel: _Panel,
    topic: PanelTopic,
    payload: Mapping[str, object],
    saved: dict[str, str],
) -> None:
    change = await panel.start(panel.runner.changed(topic.value, payload))
    try:
        await panel.close()
        assert panel.lux.calls == ["remove"]
    finally:
        panel.voxd.answer()
        await change
    assert panel.lux.calls == ["remove"]
    assert panel.voxd.saved == saved


async def test_a_correction_after_the_close_does_not_bring_the_panel_back(
    panel: _Panel,
) -> None:
    panel.voxd.is_down = True
    change = await panel.start(panel.runner.changed(PanelTopic.PROVIDER.value, _OPENAI))
    try:
        await panel.close()
    finally:
        panel.voxd.answer()
        await change
    assert panel.lux.calls == ["remove"]


async def test_a_settings_check_after_the_close_does_not_bring_the_panel_back(
    panel: _Panel,
) -> None:
    panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
    check = await panel.start(panel.runner.reconciled())
    try:
        await panel.close()
    finally:
        panel.voxd.answer()
        await check
    assert panel.lux.calls == ["remove"]


async def test_the_read_behind_a_menu_click_does_not_bring_the_panel_back(
    panel: _Panel,
) -> None:
    panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
    click = await panel.start(panel.runner.clicked())
    try:
        await panel.close()
    finally:
        panel.voxd.answer()
        await click
    assert panel.lux.calls == ["show", "remove"]


@_CHANGES
async def test_the_menu_reopens_the_panel_while_the_change_still_runs(
    panel: _Panel,
    topic: PanelTopic,
    payload: Mapping[str, object],
    saved: dict[str, str],
) -> None:
    change = await panel.start(panel.runner.changed(topic.value, payload))
    click: asyncio.Task[None] | None = None
    try:
        await panel.close()
        click = asyncio.create_task(panel.runner.clicked())
        await asyncio.sleep(0)
        assert not panel.voxd.gave_up
        assert panel.lux.calls == ["remove", "show"]
    finally:
        panel.voxd.answer()
        await change
        if click is not None:
            await click
    # The reopened panel then gets the setting that was changed before the close.
    assert panel.lux.calls[:3] == ["remove", "show", "update"]
    await panel.runner.clicked()
    assert (
        _shown_value(panel.lux.shown[-1], f"vox.panel.{topic.field_name}")
        == (payload["value"])
    )
    assert panel.voxd.saved == saved


async def test_a_close_lost_to_lux_is_raised_and_can_be_delivered_again(
    panel: _Panel,
) -> None:
    change = await panel.start(panel.runner.changed(PanelTopic.PROVIDER.value, _OPENAI))
    try:
        panel.lux.is_down = True
        with pytest.raises(HubUnavailableError):
            await panel.close()
        panel.lux.is_down = False
        await panel.close()
    finally:
        panel.voxd.answer()
        await change
    assert panel.lux.calls == ["remove"]

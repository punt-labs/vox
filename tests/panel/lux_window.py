"""An open panel over a Lux that keeps the window's elements, and can fail.

The runner, the guard, the service and the push are the real ones. The tests read
what the user would see: whether Lux has the window, and the value on each control.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.client.window_launch import WindowLaunch
from punt_lux.wire.operations import Ok, OpError, SceneShown

from panel.doubles import PANEL_LOGGER
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.config import ConfigStore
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

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.session_settings import SettingsRequest
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.voice_target import VoiceTarget
    from punt_vox.panel.radio_control import RadioSpec

__all__ = ["PROVIDER", "REFUSED", "Lux", "Panel", "Voxd"]

PROVIDER = "vox.panel.provider"
REFUSED = OpError(code="rejected", reason="bad field")


@final
class Lux:
    """The scene and frame verbs of a ``LuxClient`` over one window."""

    def __init__(self) -> None:
        # What is on screen, by element id; empty when Lux has no window.
        self.window: dict[str, dict[str, object]] = {}
        self.calls: list[str] = []
        # The launch each whole scene carried, "" for none, as Lux's client takes it.
        self.launches: list[str] = []
        self.is_down = False
        self.refusal: OpError | None = None
        # The launch Lux says no to.
        self.refused_launch = ""
        # Clear to keep every scene waiting for its answer.
        self.answers = asyncio.Event()
        self.answers.set()
        self.loses_the_next = False
        # Whether lux does what it is asked, but its answer never comes.
        self.stalls = False
        # What every scene ends in, when that is not an answer or an outage.
        self.breaks: Exception | None = None

    @property
    def scene(self) -> Lux:
        return self

    @property
    def frame(self) -> Lux:
        return self

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        launch = WindowLaunch.current().headers({}).get("X-Lux-Launch", "")
        self.launches.append(launch)
        await self._arrived("show")
        if launch and launch == self.refused_launch:
            return OpError(code="rejected", reason="Room access unavailable")
        if self.refusal is not None:
            return self.refusal
        self.window = dict(self._elements(request.elements))
        return self._took(request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest
    ) -> SceneShown | OpError:
        await self._arrived("update")
        if not self.window:
            return OpError(code="not_found", reason=f"scene {scene_id} is not shown")
        if self.refusal is not None:
            return self.refusal
        for patch in request.to_wire():
            fields = cast("dict[str, object]", patch["set"])
            self.window[str(patch["id"])].update(fields)
        return self._took(scene_id)

    async def remove(self, frame_id: str) -> Ok:
        await self._arrived("remove")
        self.window = {}
        return Ok()

    def restart(self) -> None:
        """Forget the window, as Lux does when it restarts."""
        self.window = {}

    def pick(self, element_id: str, value: int) -> None:
        """Move a control at once, as Lux does before anyone has answered."""
        self.window[element_id]["selected"] = value

    def value(self, element_id: str) -> object:
        """Return the value the user sees on a control."""
        return self.window[element_id]["selected"]

    def _took(self, scene_id: str) -> SceneShown:
        if self.stalls:
            raise HubUnavailableError("no reply within 2s")
        return SceneShown(scene_id=scene_id)

    async def _arrived(self, call: str) -> None:
        self.calls.append(call)
        await self.answers.wait()
        if self.loses_the_next:
            self.loses_the_next = False
            raise HubUnavailableError("luxd went away")
        if self.breaks is not None:
            raise type(self.breaks)(*self.breaks.args)
        if self.is_down:
            raise HubUnavailableError("luxd is not running")

    @classmethod
    def _elements(
        cls, nodes: Sequence[dict[str, object]]
    ) -> Iterator[tuple[str, dict[str, object]]]:
        for node in nodes:
            yield str(node["id"]), dict(node)
            children = cast("list[dict[str, object]]", node.get("children", []))
            yield from cls._elements(children)


@final
class Voxd:
    """A ``PanelDaemonClient`` that saves what it is asked to, or refuses it."""

    def __init__(self, store: ConfigStore) -> None:
        self._store = store
        self.held = VoiceTriple("elevenlabs", "", "benno")
        self.refuses = False
        # Whether it refuses to say what voice is selected.
        self.refuses_reads = False

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if self.refuses_reads:
            raise VoxdProtocolError("not now")
        return VoiceSelection(self.held, SelectionResult.ok, False, "")

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        if self.refuses:
            raise VoxdProtocolError("not now")
        self._store.write_fields(request.change())
        return SettingsReply(notify=request.notify, speak=request.speak)

    def voices(self, provider: VoiceTarget) -> list[str]:
        return ["alloy"] if provider.provider == "openai" else ["benno"]

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        raise NotImplementedError


@final
class Panel:
    """The real panel between ``voxd`` and ``lux``."""

    def __init__(self, root: Path) -> None:
        self.store = ConfigStore(root)
        self.store.write_fields({"notify": "y", "speak": "y"})
        self.voxd = Voxd(self.store)
        self.lux = Lux()
        # Whether a client can be built at all; luxd without a port allows none.
        self.has_port = True
        # What the next attempts to build a client raise.
        self.faults: list[Exception] = []
        self.service = VoxPanelService(self.voxd, self.store)
        self.guard = PanelGuard(self.service, self._client, PANEL_LOGGER)
        self.runner = PanelRunner(self.service, self._client, self.guard, PANEL_LOGGER)

    async def click_menu(self) -> None:
        """Click the Vox entry of the Lux menu."""
        await self.runner.clicked()

    async def click_close(self) -> None:
        """Click the close button of the window."""
        await self.runner.ended(PanelScene.FRAME_ID)

    async def pick(self, radio: RadioSpec, value: int) -> None:
        """Pick a value on a radio control, which shows it at once."""
        if self.lux.window:
            self.lux.pick(radio.element_id, value)
        await self.runner.changed(radio.topic.value, {"value": value})

    def value(self, radio: RadioSpec) -> object:
        """Return the value the user sees on a radio control."""
        return self.lux.value(radio.element_id)

    async def switch_provider(self) -> None:
        """Change the provider elsewhere, which gives two controls new ids."""
        self.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
        await self.runner.reconciled()

    def _client(self) -> LuxClient:
        if self.faults:
            raise self.faults.pop()
        if not self.has_port:
            raise HubUnavailableError("luxd has no port")
        return cast("LuxClient", self.lux)

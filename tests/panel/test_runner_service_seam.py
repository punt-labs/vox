"""The seam between a real :class:`VoxPanelService` and a real ``PanelRunner``.

``PanelRunner._applied`` once collapsed
:meth:`~punt_vox.panel.service.VoxPanelService.apply_event`'s three-way
:class:`~punt_vox.panel.control_push.ControlPush` answer back down to a bare
truthy check (``ControlPush.REFRESH if changed else ControlPush.NONE``).
Because ``ControlPush`` is a plain ``Enum`` with no ``__bool__``, every member
-- ``NONE`` and ``CORRECT`` included -- is truthy, so the ternary always
answered ``REFRESH`` regardless of what ``apply_event`` actually returned.

No existing test caught it because none crossed the seam: ``test_panel_runner``
drives ``PanelRunner`` against ``FakeService``, whose own ``apply_event`` (a
bare ``bool``) made the buggy ternary look correct; ``test_service`` drives
``VoxPanelService`` directly and correctly sees ``ControlPush.CORRECT``, but
never through a ``PanelRunner``. This module wires the two real classes
together and drives a genuine roster-fetch failure through ``changed()``, the
same path a panel control's own event handler would.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, cast, final
from unittest.mock import MagicMock

import pytest
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok, OpError

from panel.doubles import PANEL_LOGGER
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError, VoxdRejectionError
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.panel.panel_guard import PanelGuard
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_push import PanelPush
from punt_vox.panel.panel_runner import PanelRunner
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.topics import PanelTopic

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_lux.client import LuxClient
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, SceneShown, UpdateRequest

    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.voice_target import VoiceTarget
    from punt_vox.panel.ports import HubListener


def _config(voice: str | None, provider: str | None) -> VoxConfig:
    return VoxConfig(
        notify="y",
        speak="y",
        vibe_mode="auto",
        voice=voice,
        provider=provider,
        model=None,
        vibe=None,
        vibe_tags=None,
    )


class _NoSettingsClient:
    """A ``PanelDaemonClient`` base whose tests never change notify or speak."""

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        raise AssertionError(f"the panel asked voxd to write {request}")


@final
class _Store:
    """A ``SettingsSource`` double: serves the held config."""

    def __init__(self, cfg: VoxConfig) -> None:
        self._cfg = cfg
        self.written: dict[str, str] = {}

    def read(self) -> VoxConfig:
        return self._cfg

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        self.written.update(updates)


@final
class _RosterFailsAfterPrefetch(_NoSettingsClient):
    """A ``PanelDaemonClient`` double: one clean roster read, then voxd drops.

    The prefetch needs a working roster so the panel starts with real state
    to snap back to; the provider commit's own roster fetch is the one that
    fails -- what a voxd that answers once and then drops looks like from a
    click mid-flight.
    """

    def __init__(
        self, error: VoxdConnectionError | VoxdRejectionError | None = None
    ) -> None:
        self.held = _BENNO
        self.call_count = 0
        self._error = (
            error if error is not None else VoxdConnectionError("voxd unreachable")
        )

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        return _held(self.held)

    def voices(self, provider: VoiceTarget) -> list[str]:
        self.call_count += 1
        if self.call_count > 1:
            raise self._error
        return ["benno", "aria"]

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        raise NotImplementedError


@final
class _SelectFails(_NoSettingsClient):
    """A ``PanelDaemonClient`` double: the roster reads, select_voice drops."""

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if request.is_read:
            return _held(_BENNO)
        raise VoxdConnectionError("voxd unreachable")

    def voices(self, provider: VoiceTarget) -> list[str]:
        return ["benno", "aria"]

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        raise NotImplementedError


@final
class _ProviderRosters(_NoSettingsClient):
    """A ``PanelDaemonClient`` double: a mutable held choice, a roster per provider."""

    def __init__(self) -> None:
        self.held = _BENNO

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        return _held(self.held)

    def voices(self, target: VoiceTarget) -> list[str]:
        return (
            ["benno", "aria"] if target.provider == "elevenlabs" else ["alloy", "nova"]
        )

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        raise NotImplementedError


@final
class _SceneAccessor:
    """Records a full install (``show``) apart from a diff patch (``update``).

    They are recorded apart because a diff-based re-push cannot express the
    correction this test exists to prove: a ``show`` unconditionally
    reasserts every field, a patch only touches what moved against the last
    successfully pushed tree.
    """

    def __init__(self, outer: _Rest) -> None:
        self._outer = outer

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self._outer.rendered.append(request)
        return cast("SceneShown", Ok())

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        self._outer.patched.append(request)
        return cast("SceneShown", Ok())


@final
class _CallbackAccessor:
    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok | OpError:
        raise NotImplementedError


@final
class _Rest:
    """A ``PanelRestClient`` double recording installs apart from patches."""

    def __init__(self) -> None:
        self.rendered: list[RenderRequest] = []
        self.patched: list[UpdateRequest | OpError] = []
        self.scene = _SceneAccessor(self)
        self.callback = _CallbackAccessor()

    def listener(
        self,
        *,
        on_callback: CallbackHandler,
        on_event: EventHandler,
        on_connect: ConnectHandler | None = None,
    ) -> HubListener:
        raise NotImplementedError


_BENNO = VoiceTriple("elevenlabs", "", "benno")


def _held(triple: VoiceTriple) -> VoiceSelection:
    return VoiceSelection(triple, SelectionResult.ok, False, "")


def _selected(request: RenderRequest, element_id: str) -> object:
    """Return ``element_id``'s ``selected`` field from a full render, or raise."""
    for element in request.elements:
        if element.get("id") == element_id:
            return element["selected"]
    msg = f"no {element_id!r} element in the render"
    raise AssertionError(msg)


def _engine_combo(request: RenderRequest, label: str) -> tuple[str, object]:
    for element in request.elements:
        if element.get("label") == label:
            return str(element["id"]), element["selected"]
        if element.get("id") == "vox.panel.voice.row":
            for child in cast("list[dict[str, object]]", element["children"]):
                if child.get("label") == label:
                    return str(child["id"]), child["selected"]
    raise AssertionError(label)


class TestRunnerServiceSeam:
    """A real ``VoxPanelService`` driven through a real ``PanelRunner``."""

    async def test_click_replaces_stale_control_notice_and_poll_clears_recovery(
        self, tmp_path: Path
    ) -> None:
        client = MagicMock(spec=VoxClientSync)
        client.select_voice.return_value = VoiceSelection(
            _BENNO, SelectionResult.no_credentials, False, "Restore ElevenLabs"
        )
        service = VoxPanelService(client, ConfigStore(tmp_path))
        service.note_control_rejected("model")
        rest = _Rest()

        def rest_factory() -> LuxClient:
            return cast("LuxClient", rest)

        guard = PanelGuard(service, rest_factory, PANEL_LOGGER)
        runner = PanelRunner(service, rest_factory, guard, PANEL_LOGGER)
        await runner.clicked()
        assert "Restore ElevenLabs" in service.scene().notice.message
        assert "reverted" not in service.scene().notice.message
        client.select_voice.return_value = _held(_BENNO)
        client.voices.side_effect = [["benno"]]
        await runner.reconciled()
        assert service.scene().notice == PanelNotice.silent()
        assert service.scene().state.roster == ("benno",)

    async def test_a_first_menu_install_is_not_confirmed_until_it_answers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        client = _ProviderRosters()
        service = VoxPanelService(client, store)
        service.prefetch()
        rest = _Rest()
        started, release = asyncio.Event(), asyncio.Event()

        async def fail_after_wait(
            accessor: _SceneAccessor, request: RenderRequest
        ) -> SceneShown | OpError:
            started.set()
            await release.wait()
            raise HubUnavailableError("menu install did not land")

        def rest_factory() -> LuxClient:
            return cast("LuxClient", rest)

        monkeypatch.setattr(_SceneAccessor, "show", fail_after_wait)
        runner = PanelRunner(
            service,
            rest_factory,
            PanelGuard(service, rest_factory, PANEL_LOGGER),
            PANEL_LOGGER,
        )
        click = asyncio.create_task(runner.clicked())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            client.held = VoiceTriple("elevenlabs", "", "aria")
            assert not await service.reconcile()
        finally:
            release.set()
            await click
        assert service.scene().state.voice == "benno"

    async def test_a_menu_install_lost_to_lux_keeps_the_poll_on_the_open_panel(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A click lost to Lux steps the open panel back; it neither closes nor opens.

        The panel was open before the click, so the poll waits for the click,
        then pushes the provider change onto the panel the user still has open
        -- the new provider's combo is a new tree, so that push is a show, and
        Lux is still gone for it too.
        """
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        loop = asyncio.get_running_loop()
        reading, release = asyncio.Event(), threading.Event()
        client = MagicMock(spec=VoxClientSync)

        def voices(target: VoiceTarget) -> list[str]:
            if target.provider == "elevenlabs":
                return ["benno", "aria"]
            loop.call_soon_threadsafe(reading.set)
            assert release.wait(5)
            return ["af"]

        client.voices.side_effect = voices
        client.select_voice.return_value = _held(_BENNO)
        service = VoxPanelService(client, store)
        service.prefetch()
        rest = _Rest()

        def rest_factory() -> LuxClient:
            return cast("LuxClient", rest)

        await service.install_scene(rest_factory())
        runner = PanelRunner(
            service,
            rest_factory,
            PanelGuard(service, rest_factory, PANEL_LOGGER),
            PANEL_LOGGER,
        )
        calls: list[RenderRequest] = []
        installing, fail_install, refreshing = (
            asyncio.Event(),
            asyncio.Event(),
            asyncio.Event(),
        )
        refresh = PanelPush.refresh

        async def failed_install(
            accessor: _SceneAccessor, request: RenderRequest
        ) -> SceneShown | OpError:
            calls.append(request)
            installing.set()
            await fail_install.wait()
            raise HubUnavailableError("menu install lost Lux")

        async def track_refresh(
            push: PanelPush, client: LuxClient, request: RenderRequest
        ) -> None:
            refreshing.set()
            await refresh(push, client, request)

        monkeypatch.setattr(_SceneAccessor, "show", failed_install)
        monkeypatch.setattr(PanelPush, "refresh", track_refresh)
        client.select_voice.return_value = _held(VoiceTriple("espeak", "", "af"))
        poll = asyncio.create_task(runner.reconciled())
        click: asyncio.Task[None] | None = None
        try:
            await asyncio.wait_for(reading.wait(), timeout=5)
            click = asyncio.create_task(runner.clicked())
            await asyncio.wait_for(installing.wait(), timeout=5)
            release.set()
            await asyncio.wait_for(refreshing.wait(), timeout=5)
            assert not poll.done()
        finally:
            release.set()
            fail_install.set()
            if click is not None:
                await click
            await poll
        assert service.scene().state.provider == "espeak"
        assert len(calls) == 2  # the click's install, then the poll's
        assert await service.reconcile() is False  # nothing new in the daemon

    async def test_an_external_voice_write_patches_only_an_installed_panel(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        client = _RosterFailsAfterPrefetch()
        service = VoxPanelService(client, store)
        rest = _Rest()

        def rest_factory() -> LuxClient:
            return cast("LuxClient", rest)

        guard = PanelGuard(service, rest_factory, PANEL_LOGGER)
        runner = PanelRunner(service, rest_factory, guard, PANEL_LOGGER)
        await runner.warmed()
        await runner.reconciled()
        assert rest.rendered == []
        assert rest.patched == []

        await service.install_scene(rest_factory())
        client.held = VoiceTriple("elevenlabs", "", "aria")
        await runner.reconciled()
        await runner.reconciled()

        assert client.call_count == 1
        assert len(rest.rendered) == 1
        assert len(rest.patched) == 1
        assert not isinstance(rest.patched[0], OpError)
        assert rest.patched[0].to_wire() == [
            {
                "id": _engine_combo(rest.rendered[0], "Speaker")[0],
                "set": {"selected": 2},
            }
        ]

    async def test_a_reverted_external_edit_clears_only_the_poll_warning(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs"})
        client = _RosterFailsAfterPrefetch()
        service = VoxPanelService(client, store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))

        client.held = VoiceTriple("espeak", "", "af")
        assert await service.reconcile()
        assert service.scene().notice == PanelNotice.voxd_unavailable()

        client.held = _BENNO
        assert await service.reconcile()
        assert not service.scene().notice.is_present

        service.note_control_rejected("voice")
        client.held = VoiceTriple("elevenlabs", "", "aria")
        assert await service.reconcile()
        assert service.scene().notice == PanelNotice.control_rejected("voice")

    async def test_a_refused_external_roster_fetch_keeps_the_confirmed_picker(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        client = _RosterFailsAfterPrefetch(VoxdRejectionError("roster refused"))
        service = VoxPanelService(client, store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))
        before = service.scene()

        client.held = VoiceTriple("openai", "tts-1", "alloy")
        assert await service.reconcile()
        assert service.scene().notice == PanelNotice.voxd_rejected("roster refused")
        assert service.scene().state.roster == before.state.roster
        assert service.scene().state.provider == before.state.provider
        assert service.scene().state.voice == before.state.voice

    async def test_an_external_valid_model_with_a_roster_refusal_keeps_the_picker(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "openai", "model": "tts-1", "voice": "alloy"})
        reason = "OpenAI credentials unavailable"
        client = MagicMock(spec=VoxClientSync)
        client.voices.side_effect = [["alloy", "ash"], VoxdRejectionError(reason)]
        client.select_voice.return_value = _held(
            VoiceTriple("openai", "tts-1", "alloy")
        )
        service = VoxPanelService(client, store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))

        client.select_voice.return_value = _held(
            VoiceTriple("openai", "tts-1-hd", "alloy")
        )
        assert await service.reconcile()
        scene = service.scene()
        assert scene.notice == PanelNotice.voxd_rejected(reason)
        assert scene.state.model == "tts-1"
        assert scene.state.roster == ("alloy", "ash")
        assert scene.state.voice == "alloy"

    async def test_an_unreadable_config_and_control_notices_both_show(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path, durable_only=True)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        service = VoxPanelService(_ProviderRosters(), store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))
        control_notice = PanelNotice.control_rejected("voice")
        service.note_control_rejected("voice")
        assert service.scene().notice == control_notice
        path = tmp_path / "vox.local.md"
        original = path.read_bytes()

        path.write_bytes(b"\xff")
        assert await service.reconcile()
        unreadable = PanelNotice.config_unreadable()
        assert (
            service.scene().notice.message
            == f"{control_notice.message}\n{unreadable.message}"
        )

        service.note_control_rejected("model")
        latest_control = PanelNotice.control_rejected("model")
        assert (
            service.scene().notice.message
            == f"{latest_control.message}\n{unreadable.message}"
        )

        path.write_bytes(original)
        assert await service.reconcile()
        assert service.scene().notice == latest_control

    @pytest.mark.parametrize("external", [True, False], ids=["poll", "menu"])
    @pytest.mark.parametrize(
        ("bad_config", "diagnostic"),
        [
            pytest.param(b"\xff", "UnicodeDecodeError", id="invalid-utf8"),
            pytest.param(
                b"---\nprovider: elevenlabs\nvoice: aria\n",
                "no closing ---",
                id="unclosed-frontmatter",
            ),
        ],
    )
    async def test_an_unreadable_config_cannot_replace_confirmed_settings(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        external: bool,
        bad_config: bytes,
        diagnostic: str,
    ) -> None:
        store = ConfigStore(tmp_path, durable_only=True)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        service = VoxPanelService(_RosterFailsAfterPrefetch(), store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))
        path = tmp_path / "vox.local.md"
        original = path.read_bytes()

        path.write_bytes(bad_config)
        if external:
            assert await service.reconcile()
        else:
            assert service.refresh()
        assert service.scene().state.voice == "benno"
        assert service.scene().notice == PanelNotice.config_unreadable()
        assert diagnostic in caplog.text
        assert not await service.reconcile()

        path.write_bytes(original)
        assert await service.reconcile()
        assert service.scene().state.voice == "benno"
        assert not service.scene().notice.is_present

    async def test_an_unreadable_local_file_blocks_strict_refresh(
        self, tmp_path: Path
    ) -> None:
        store = ConfigStore(tmp_path, durable_only=True)
        store.write_fields({"provider": "elevenlabs", "voice": "benno"})
        service = VoxPanelService(_RosterFailsAfterPrefetch(), store)
        service.prefetch()
        await service.install_scene(cast("LuxClient", _Rest()))

        (tmp_path / "vox.local.md").write_bytes(b"\xff")
        assert await service.reconcile()
        assert service.scene().state.voice == "benno"
        assert service.scene().notice == PanelNotice.config_unreadable()

    async def test_a_select_voice_failure_during_a_provider_commit_corrects(
        self,
    ) -> None:
        client = _SelectFails()
        store = _Store(_config(voice="benno", provider="elevenlabs"))
        service = VoxPanelService(client, store)
        rest = _Rest()

        def rest_factory() -> LuxClient:
            return cast("LuxClient", rest)

        guard = PanelGuard(service, rest_factory, PANEL_LOGGER)
        runner = PanelRunner(service, rest_factory, guard, PANEL_LOGGER)

        # Establish the panel's first render -- the "last successfully pushed"
        # baseline a diff-based re-push would compare its next plan against.
        await runner.warmed()
        await service.install_scene(rest_factory())
        assert len(rest.rendered) == 1
        # One past its position in the enum: the combo leads with ``(none)``.
        elevenlabs_index = PROVIDER_NAMES.index("elevenlabs") + 1
        assert _selected(rest.rendered[0], "vox.panel.provider") == elevenlabs_index

        # The widget already shows "espeak" the instant the click fires; the
        # roster fetch behind this commit then fails, so ``_state`` never
        # moves off "elevenlabs" -- the regression this seam test
        # guards: a diff-based re-push always looked like the right answer
        # against a fake that couldn't tell REFRESH from CORRECT.
        espeak_index = PROVIDER_NAMES.index("espeak") + 1
        await runner.changed(PanelTopic.PROVIDER.value, {"value": espeak_index})

        # A full reinstall, not a diff patch: the corrective render must
        # reassert the control's true (unchanged) field over the widget's
        # wrong guess, which a patch -- finding nothing changed to diff --
        # would skip entirely.
        assert len(rest.rendered) == 2
        [check] = rest.patched  # whether lux still has the window
        assert not isinstance(check, OpError)
        assert [patch["id"] for patch in check.to_wire()] == [PanelScene.STATUS_ID]
        assert _selected(rest.rendered[1], "vox.panel.provider") == elevenlabs_index
        assert store.written == {}

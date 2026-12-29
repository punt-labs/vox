"""Tests for :mod:`punt_vox.panel.service`."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Protocol, cast, final

import pytest
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok, OpError

from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRejectionError,
)
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.errors import ConfigValueError
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.ports import SettingsSource
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.state import PanelState
from punt_vox.panel.topics import PanelTopic

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_lux.applets import ClickLatency
    from punt_lux.client import LuxClient
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, SceneShown, UpdateRequest

    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.types.vox_config import VoxConfig
    from punt_vox.panel.ports import HubListener, PanelDaemonClient


class _WritableStore(SettingsSource, Protocol):
    """The in-memory settings a test reads, which its daemon double writes."""

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write fields atomically."""
        ...


def _service(
    client: PanelDaemonClient, store: _WritableStore, repo: str | None = None
) -> VoxPanelService:
    """Build the service; a daemon double writes into *store*, as voxd writes files."""
    if isinstance(client, _FakeDaemonClient):
        client.store = store
    return VoxPanelService(client, store, repo)


class _FakeDaemonClient:
    """A ``PanelDaemonClient`` double: canned voices, and a raise-toggle synth."""

    def __init__(
        self,
        voices: list[str] | None = None,
        *,
        raise_on_synth: bool = False,
        voices_by_provider: dict[str, list[str]] | None = None,
        selections: list[VoiceSelection] | None = None,
        held: VoiceTriple | None = None,
        nothing_usable: bool = False,
    ) -> None:
        self._nothing_usable = nothing_usable
        self._selections = selections or []
        self.held = held or VoiceTriple("elevenlabs", "", "roger")
        self._voices = voices if voices is not None else ["aria", "roger"]
        self._voices_by_provider = voices_by_provider or {}
        self._raise_on_synth = raise_on_synth
        self.synth_calls: list[tuple[str, SynthesisSpec | None]] = []
        self.roster_reads = 0
        self.roster_reads_by_provider: list[str | None] = []
        self.store: _WritableStore | None = None

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if request.is_read and self._nothing_usable:
            return VoiceSelection(None, SelectionResult.nothing_usable, False, "")
        if request.is_read:
            return VoiceSelection(self.held, SelectionResult.ok, False, "")
        return self._selections.pop(0)

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Write the request into the bound store, as voxd writes the files."""
        updates = request.change()
        assert self.store is not None, "the test bound no store to this client"
        self.store.write_fields(updates)
        return SettingsReply(notify=updates.get("notify"), speak=updates.get("speak"))

    def voices(self, provider: VoiceTarget) -> list[str]:
        self.roster_reads += 1
        self.roster_reads_by_provider.append(provider.provider)
        if provider.provider in self._voices_by_provider:
            return self._voices_by_provider[provider.provider]
        return self._voices

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        if self._raise_on_synth:
            msg = "voxd unreachable"
            raise VoxdConnectionError(msg)
        self.synth_calls.append((text, spec))
        return {}  # type: ignore[return-value]


@final
class _FakeStore:
    """A ``SettingsStore`` double: an in-memory dict of written fields."""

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
        if check is not None:
            check(
                {
                    "provider": self._cfg.provider or "",
                    "model": self._cfg.model or "",
                }
                | self.written
            )
        self.written.update(updates)


def _patched_ids(rest: _FakeRest) -> list[list[object]]:
    """Return the elements each update wrote to."""
    return [[patch["id"] for patch in batch] for batch in rest.patched]


@final
class _FakeSceneAccessor:
    def __init__(self, outer: _FakeRest) -> None:
        self._outer = outer

    async def show(self, request: RenderRequest | OpError) -> SceneShown | OpError:
        if self._outer._refuse:
            return OpError(code="not_found", reason="no such scene")
        if isinstance(request, OpError):
            return request
        self._outer.rendered.append(request)
        return cast("SceneShown", Ok())

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        if self._outer._refuse:
            return OpError(code="not_found", reason="no such scene")
        if isinstance(request, OpError):
            return request
        self._outer.patched.append(request.to_wire())
        return cast("SceneShown", Ok())


@final
class _FakeCallbackAccessor:
    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok | OpError:
        raise NotImplementedError


@final
class _DownSceneAccessor:
    """What a stopped luxd looks like from the panel's push path."""

    async def show(self, request: RenderRequest | OpError) -> SceneShown | OpError:
        raise HubUnavailableError("luxd is not running")

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        raise HubUnavailableError("luxd is not running")


@final
class _DownRest:
    def __init__(self) -> None:
        self.scene = _DownSceneAccessor()
        self.callback = _FakeCallbackAccessor()

    def listener(
        self,
        *,
        on_callback: CallbackHandler,
        on_event: EventHandler,
        on_connect: ConnectHandler | None = None,
    ) -> HubListener:
        raise NotImplementedError


@final
class _FakeFrameAccessor:
    """Record the frames the panel removes after the user closed them."""

    def __init__(self, removed: list[str]) -> None:
        self._removed = removed

    async def remove(self, frame_id: str) -> Ok:
        self._removed.append(frame_id)
        return Ok()


@final
class _FakeRest:
    """A ``PanelRestClient`` double recording shows and patches apart.

    They are recorded apart because they mean different things on screen: a show
    replaces the whole tree, a patch must leave focus and tab state exactly where
    the user put them.
    """

    def __init__(self, *, refuse: bool = False) -> None:
        self._refuse = refuse
        self.rendered: list[RenderRequest] = []
        self.patched: list[list[dict[str, object]]] = []
        self.removed: list[str] = []
        self.scene = _FakeSceneAccessor(self)
        self.callback = _FakeCallbackAccessor()
        self.frame = _FakeFrameAccessor(self.removed)

    def listener(
        self,
        *,
        on_callback: CallbackHandler,
        on_event: EventHandler,
        on_connect: ConnectHandler | None = None,
    ) -> HubListener:
        raise NotImplementedError


def _held_reply() -> VoiceSelection:
    """The reply a daemon holding the default test choice gives a read."""
    return VoiceSelection(
        VoiceTriple("elevenlabs", "", "roger"), SelectionResult.ok, False, ""
    )


def _config(
    voice: str | None = "roger",
    provider: str | None = "elevenlabs",
    model: str | None = None,
) -> VoxConfig:
    """Return a ``VoxConfig`` for panel tests.

    The default provider is ``"elevenlabs"`` because :class:`PanelState.read`
    no longer fetches a roster when ``cfg.provider`` is unset (state is the
    sole authority on which provider voxd runs, per ``session_spec``). A
    default-provider config lets tests that exercise the daemon-side
    roster-fetch path (broken client, misbehaving client, cascade) hit that
    path; a test that specifically means to exercise the unset-provider
    branch overrides with ``provider=None``.
    """
    from punt_vox.core.types.vox_config import VoxConfig

    return VoxConfig(
        notify="y",
        speak="y",
        vibe_mode="auto",
        voice=voice,
        provider=provider,
        model=model,
        vibe=None,
        vibe_tags=None,
    )


def _openai_index() -> int:
    """Return the combo index a click on the ``openai`` provider carries.

    One past its position in the enum: every non-empty combo is rendered
    with a leading ``(none)`` entry, so the real choices start at 1.
    """
    from punt_vox.core.types.provider_names import PROVIDER_NAMES

    return PROVIDER_NAMES.index("openai") + 1


def _selected(request: RenderRequest, element_id: str) -> object:
    """Return ``element_id``'s ``selected`` field from a full render, or raise.

    A full :class:`~punt_lux.RenderRequest` always carries every element, so a
    missing id is a test-setup bug, not a legitimate absence -- raise rather
    than return ``None`` and let a typo read as a false failure two lines away.
    """
    for element in request.elements:
        if element.get("id") == element_id:
            return element["selected"]
    msg = f"no {element_id!r} element in the render"
    raise AssertionError(msg)


class TestPrefetch:
    def test_reads_settings_into_held_state(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        service.prefetch()
        assert service.scene().state.voice == "roger"

    def test_daemon_unavailable_keeps_the_empty_default(self) -> None:
        class _BrokenClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = _service(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.prefetch()
        assert service.scene().state.voice == PanelState.empty().voice

    def test_daemon_unavailable_sets_the_notice(self) -> None:
        class _BrokenClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = _service(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.prefetch()
        assert service.scene().notice == PanelNotice.voxd_unavailable()

    def test_a_real_bug_in_the_roster_read_propagates(self) -> None:
        """Only the voxd-unreachable transient is swallowed -- a protocol bug is not."""

        class _MisbehavingClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                msg = "unexpected reply"
                raise VoxdProtocolError(msg)

            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "unexpected reply"
                raise VoxdProtocolError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = _service(_MisbehavingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        with pytest.raises(VoxdProtocolError):
            service.prefetch()


class TestApplyEvent:
    @pytest.mark.parametrize("speak", ["n", "y"])
    @pytest.mark.parametrize(
        ("selection", "notify"),
        [(0, "n"), (1, "y"), (2, "c")],
        ids=["off", "on", "continuous"],
    )
    def test_notify_preserves_mic_mode_in_config_and_scene(
        self, tmp_path: Path, selection: int, notify: str, speak: str
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"notify": "y", "speak": speak})
        service = _service(_FakeDaemonClient(), store)
        service.prefetch()

        changed = service.apply_event(PanelTopic.NOTIFY, {"value": selection})

        assert changed is ControlPush.REFRESH
        config = ConfigStore(tmp_path).read()
        scene = service.scene()
        assert (config.notify, config.speak) == (notify, speak)
        assert (scene.state.notify, scene.state.speak) == (notify, speak)

    def test_voice_writes_the_code_and_updates_state(self) -> None:
        service = _service(_FakeDaemonClient(), (store := _FakeStore(_config())))
        service.apply_event(PanelTopic.SPEAK, {"value": 0})
        assert store.written["speak"] == "n"
        assert service.scene().state.speak == "n"

    def test_voice_preview_does_not_write_and_reports_no_repush(self) -> None:
        client = _FakeDaemonClient()
        service = _service(client, _FakeStore(_config()))
        service.prefetch()
        changed = service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert changed is ControlPush.NONE
        # The preview fills provider from SessionSpec so the wire names the provider
        # alongside the candidate voice.
        expected = (
            "This is my voice.",
            SynthesisSpec(voice="roger", provider="elevenlabs"),
        )
        assert client.synth_calls == [expected]

    def test_voice_preview_with_no_voice_selected_says_so(self) -> None:
        """A ▶ press that plays nothing must not also change nothing on screen.

        Skipping in silence gave the user a button that swallowed the click:
        no audio, no notice, no scene change, and only a daemon log line
        recording that anything happened at all.
        """
        client = _FakeDaemonClient(nothing_usable=True)
        service = _service(client, _FakeStore(_config(voice=None)))
        service.prefetch()
        changed = service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert client.synth_calls == []
        assert changed is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.no_voice_selected()

    def test_a_heard_preview_clears_a_stale_voxd_warning(self) -> None:
        """Audio the user just heard is proof the warning about voxd is stale.

        The preview is the one action that proves voxd answered, so leaving
        a "voxd is unreachable" line standing after one plays contradicts
        the evidence in the user's ears.
        """
        client = _FakeDaemonClient()
        service = _service(client, _FakeStore(_config()))
        service.prefetch()
        service.note_rejection("voxd said no")
        assert service.scene().notice.is_present

        changed = service.apply_event(PanelTopic.VOICE_PREVIEW, {})

        assert changed is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.silent()
        assert len(client.synth_calls) == 1
        # The already-silent case is the complementary branch, and
        # ``test_voice_preview_does_not_write_and_reports_no_repush`` above
        # already pins it: a heard preview over a clean band asks for
        # nothing.

    def test_voice_preview_survives_an_unavailable_voxd(self) -> None:
        client = _FakeDaemonClient(raise_on_synth=True)
        service = _service(client, _FakeStore(_config()))
        service.prefetch()
        # Must not raise -- a preview failure is logged, never propagated.
        changed = service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert changed is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.voxd_unavailable()

    def test_voice_preview_warns_under_the_service_logger(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The preview is one of the panel's controls; its warning must read
        # under the same logger name as every other control's.
        service = _service(
            _FakeDaemonClient(raise_on_synth=True), _FakeStore(_config())
        )
        service.prefetch()
        with caplog.at_level(logging.WARNING, logger="punt_vox.panel.service"):
            service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert [
            r.name for r in caplog.records if "voice preview" in r.getMessage()
        ] == ["punt_vox.panel.service"]

    @pytest.mark.parametrize("rejected", [False, True])
    def test_refresh_does_not_overwrite_concurrent_model_pick(
        self, rejected: bool
    ) -> None:
        """RejectStaleRefresh preserves the newer model and its roster."""
        picked = VoiceSelection(
            VoiceTriple("openai", "gpt-4o-mini-tts", "alloy"),
            SelectionResult.ok,
            False,
            "",
        )

        class _RacingClient(_FakeDaemonClient):
            race = False

            def voices(self, provider: VoiceTarget) -> list[str]:
                target = provider
                if target.model == "gpt-4o-mini-tts":
                    return ["alloy", "marin"]
                assert target == VoiceTarget("openai", "tts-1")
                if self.race:
                    service.apply_event(PanelTopic.MODEL, {"value": 3})
                    if rejected:
                        raise VoxdRejectionError("old roster refused")
                return ["alloy"]

        client = _RacingClient(
            selections=[picked], held=VoiceTriple("openai", "tts-1", "alloy")
        )
        store = _FakeStore(_config(provider="openai", model="tts-1", voice="alloy"))
        service = _service(client, store)
        service.prefetch()
        client.race = True
        # A voice the roster on screen lacks, so the refresh fetches its roster.
        client.held = VoiceTriple("openai", "tts-1", "nova")

        service.refresh()

        assert store.written == {}
        assert service.scene().state.model == "gpt-4o-mini-tts"
        assert service.scene().state.roster == ("alloy", "marin")

    def test_voice_preview_lets_a_real_bug_propagate(self) -> None:
        """Only the voxd-unreachable transient is swallowed -- a protocol bug is not."""

        class _MisbehavingClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                return _held_reply()

            def voices(self, provider: VoiceTarget) -> list[str]:
                return ["roger"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                msg = "unexpected reply"
                raise VoxdProtocolError(msg)

        service = _service(_MisbehavingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.prefetch()
        with pytest.raises(VoxdProtocolError):
            service.apply_event(PanelTopic.VOICE_PREVIEW, {})

    def test_write_failure_propagates_to_the_caller(self) -> None:
        """A persist failure is never swallowed -- the leg decides how to recover."""

        class _FailingStore:
            def read(self) -> VoxConfig:
                return _config()

            def write_fields(
                self,
                updates: dict[str, str],
                *,
                check: Callable[[dict[str, str]], None] | None = None,
            ) -> None:
                msg = "disk full"
                raise OSError(msg)

        service = _service(_FakeDaemonClient(), _FailingStore())
        with pytest.raises(OSError, match="disk full"):
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})

    def test_a_refused_value_propagates_as_its_own_type(self) -> None:
        """A value the store will not serialize is not a malformed payload.

        Both are ``ValueError``s, and the runner tells them apart only by the
        subclass -- so this must reach it wearing that type, not flattened
        into the bare ``ValueError`` a bad payload raises.
        """

        class _RefusingStore:
            def read(self) -> VoxConfig:
                return _config()

            def write_fields(
                self,
                updates: dict[str, str],
                *,
                check: Callable[[dict[str, str]], None] | None = None,
            ) -> None:
                msg = "config values must not contain double-quotes"
                raise ConfigValueError(msg)

        service = _service(_FakeDaemonClient(), _RefusingStore())
        with pytest.raises(ConfigValueError, match="double-quotes"):
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})

    def test_unknown_topic_is_ignored(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        assert service.apply_event("vox.unknown", {}) is ControlPush.NONE

    @pytest.mark.parametrize("payload", [{}, {"value": "not-an-int"}, {"value": True}])
    def test_missing_or_wrong_typed_value_raises(
        self, payload: dict[str, object]
    ) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        with pytest.raises(TypeError, match="value"):
            service.apply_event(PanelTopic.NOTIFY, payload)


class TestPushScene:
    async def test_a_push_to_a_closed_panel_puts_nothing_on_the_wire(self) -> None:
        # Only the Vox menu click opens the panel; a background push never does.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.push_scene(cast("LuxClient", rest))
        assert (rest.rendered, rest.patched) == ([], [])

    async def test_install_shows_the_held_scene(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        assert [request.scene_id for request in rest.rendered] == ["vox.panel"]

    async def test_luxd_refusal_is_logged_not_raised(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(
            cast("LuxClient", _FakeRest(refuse=True))
        )  # must not raise

    async def test_a_window_lux_no_longer_has_closes_the_panel(self) -> None:
        # The panel stays closed through every later change until the user
        # reopens it.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(cast("LuxClient", _FakeRest()))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        await service.push_scene(cast("LuxClient", _FakeRest(refuse=True)))

        rest = _FakeRest()
        service.apply_event(PanelTopic.NOTIFY, {"value": 2})
        await service.push_scene(cast("LuxClient", rest))

        assert (rest.rendered, rest.patched) == ([], [])

    async def test_an_absent_luxd_propagates_and_the_next_push_sends_everything(
        self,
    ) -> None:
        # The outage guard around the caller owns the throttled reporting, so the
        # error has to reach it. The panel stays open, and since a control may show
        # its own guess, the next push writes every field.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(cast("LuxClient", _FakeRest()))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        with pytest.raises(HubUnavailableError):
            await service.push_scene(cast("LuxClient", _DownRest()))

        rest = _FakeRest()
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 1
        assert _patched_ids(rest) == [[PanelScene.STATUS_ID]]

    async def test_polling_stops_once_the_window_is_gone_until_the_menu_reopens(
        self, tmp_path: Path
    ) -> None:
        """PollInactive skips a closed panel until the Vox menu click."""
        store = ConfigStore(tmp_path)
        service = _service(_FakeDaemonClient(), store)
        rest = cast("LuxClient", _FakeRest())
        await service.install_scene(rest)

        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        await service.push_scene(cast("LuxClient", _FakeRest(refuse=True)))

        store.write_fields({"notify": "n"})
        assert not await service.reconcile()
        assert not await service.reconcile()
        await service.install_scene(rest)
        assert await service.reconcile()

    async def test_the_user_closing_the_panel_keeps_it_closed(self) -> None:
        # The x button: lux relays the end, the panel removes its content, and
        # no later change shows it again.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        await service.end_scene(lambda: cast("LuxClient", rest), "vox.panel")

        service.apply_event(PanelTopic.NOTIFY, {"value": 2})
        await service.push_scene(cast("LuxClient", rest))
        await service.correct_scene(cast("LuxClient", rest))

        assert (len(rest.rendered), rest.patched, rest.removed) == (
            1,
            [],
            ["vox.panel"],
        )

    async def test_the_menu_reopens_a_closed_panel_with_the_current_state(
        self,
    ) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        await service.end_scene(lambda: cast("LuxClient", rest), "vox.panel")
        service.apply_event(PanelTopic.NOTIFY, {"value": 2})

        await service.install_scene(cast("LuxClient", rest))

        assert _selected(rest.rendered[-1], "vox.panel.notify") == 2


class TestRefreshDoesNotReinstall:
    async def test_a_second_push_of_a_changed_scene_patches(self) -> None:
        # Every control change must patch, not re-show: a re-show replaces the
        # whole tree under a radio button the user is still clicking.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 1  # NOT re-installed
        assert [entry["id"] for entry in rest.patched[0]] == ["vox.panel.notify"]

    async def test_an_unchanged_scene_puts_nothing_on_the_wire(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 1
        assert rest.patched == []

    async def test_a_provider_change_reinstalls_the_model_combo_with_its_selection(
        self,
    ) -> None:
        store = _FakeStore(_config(provider="elevenlabs", model="eleven_flash_v2_5"))
        openai = VoiceSelection(
            VoiceTriple("openai", "tts-1", "alloy"), SelectionResult.ok, False, ""
        )
        service = _service(_FakeDaemonClient(selections=[openai]), store)
        service.refresh()
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))

        service.apply_event(PanelTopic.PROVIDER, {"value": _openai_index()})
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 2
        assert _patched_ids(rest) == [[PanelScene.STATUS_ID]]
        before, after = (
            next(
                element
                for element in request.elements
                if element.get("label") == "Model"
            )
            for request in rest.rendered
        )
        assert before["id"] != after["id"]
        assert after["items"] == ["(none)", "tts-1", "tts-1-hd", "gpt-4o-mini-tts"]
        assert after["selected"] == 1


class TestInstallScene:
    async def test_install_shows_even_when_nothing_changed(self) -> None:
        # The Vox menu click's answer is the whole scene, shown in full.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        await service.install_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 2
        assert rest.patched == []


class TestCorrectScene:
    """regression: a failure snap-back must reassert the control field.

    ``push_scene`` (the diff-based refresh) computes its patch against the
    last render this session successfully pushed -- which, after any of
    these failures, is exactly what the corrective render says again, save
    for the notice (or, in the malformed-payload case, not even that). A
    diff sees nothing changed and skips the control's field entirely, so
    the optimistic value the widget already applied client-side never gets
    corrected. ``correct_scene`` must reinstall an open panel in full instead.
    """

    async def test_a_write_failure_snap_back_reasserts_the_control_on_the_wire(
        self,
    ) -> None:
        class _AlwaysFailsToWrite:
            def read(self) -> VoxConfig:
                return _config()

            def write_fields(
                self,
                updates: dict[str, str],
                *,
                check: Callable[[dict[str, str]], None] | None = None,
            ) -> None:
                msg = "disk full"
                raise OSError(msg)

        service = _service(_FakeDaemonClient(), _AlwaysFailsToWrite())
        service.refresh()
        rest = _FakeRest()

        # notify="y" is index 1 in NOTIFY_SPEC's codes ("n", "y", "c").
        await service.install_scene(cast("LuxClient", rest))
        assert _selected(rest.rendered[0], "vox.panel.notify") == 1

        # The user clicks "Continuous" (index 2); the widget applies that
        # optimistically the instant it fires. The write to disk then fails,
        # so vox's own model never moves off "y"/index 1.
        with pytest.raises(OSError, match="disk full"):
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})
        service.recover_from_write_failure("notify", "disk full")

        await service.correct_scene(cast("LuxClient", rest))

        # A full reinstall, not a patch: the corrective render is otherwise
        # byte-identical to the one already pushed -- only the notice moved
        # -- so a diff-based push would find no reason to touch "selected"
        # at all. Only a full install unconditionally reasserts it, snapping
        # the widget back from the "Continuous" it never really landed.
        assert len(rest.rendered) == 2
        assert _patched_ids(rest) == [[PanelScene.STATUS_ID]]
        assert _selected(rest.rendered[1], "vox.panel.notify") == 1

    async def test_a_correction_reinstalls_even_when_nothing_at_all_changed(
        self,
    ) -> None:
        # The malformed-event branch sets no notice and touches no state, so
        # the corrective render is not merely unpatchable -- it is byte-
        # identical to the last one pushed. A diff-based push would plan a
        # ``NoPush`` and put nothing at all on the wire; a correction must
        # still reinstall, because the widget's own guess is still wrong.
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        service.refresh()
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        await service.correct_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 2
        assert _patched_ids(rest) == [[PanelScene.STATUS_ID]]
        assert _selected(rest.rendered[1], "vox.panel.notify") == 1


class TestRefreshAndRecover:
    def test_refresh_clears_a_stale_notice(self) -> None:
        # synthesize fails (sets the notice) but voices() still works, so a
        # later refresh -- e.g. the next click -- can clear it.
        client = _FakeDaemonClient(raise_on_synth=True)
        service = _service(client, _FakeStore(_config()))
        service.prefetch()
        service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert service.scene().notice != PanelNotice.silent()

        service.refresh()
        assert service.scene().notice == PanelNotice.silent()

    def test_recover_from_write_failure_resyncs_and_flags_the_scene(self) -> None:
        store = _FakeStore(_config(voice="roger"))
        service = _service(_FakeDaemonClient(), store)
        service.recover_from_write_failure("notify", "disk full")
        scene = service.scene()
        assert scene.state.voice == "roger"  # re-read from the real source of truth
        assert scene.notice == PanelNotice.write_failed("notify", "disk full")

    def test_recover_from_write_failure_when_resync_also_fails_composes_both(
        self,
    ) -> None:
        """The specific write-failure notice must not be discarded for a
        generic voxd-unavailable one when the confirming resync also fails --
        two unrelated subsystems failed, and the message must say both."""

        class _BrokenClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = _service(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.recover_from_write_failure("notify", "disk full")
        notice = service.scene().notice
        assert notice == PanelNotice.write_failed_and_voxd_unavailable(
            "notify", "disk full"
        )
        assert "notify" in notice.message
        assert "voxd" in notice.message

    def test_recover_from_write_failure_when_resync_is_rejected_composes_both(
        self,
    ) -> None:
        """The write-failure notice must not be dropped when the confirming
        resync hits a wire rejection -- two unrelated failures (disk, voxd
        rejection), each must survive into the scene message."""
        detail = "Unknown provider 'openai'"

        class _RejectingClient:
            def select_voice(self, request: SelectionRequest) -> VoiceSelection:
                raise VoxdRejectionError(detail)

            def voices(self, provider: VoiceTarget) -> list[str]:
                raise VoxdRejectionError(detail)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = _service(_RejectingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.recover_from_write_failure("notify", "disk full")
        notice = service.scene().notice
        assert notice == PanelNotice.write_failed_and_voxd_rejected(
            "notify", "disk full", detail
        )
        assert "notify" in notice.message
        assert detail in notice.message


class TestNoteRejection:
    def test_flags_the_scene_with_the_reason_voxd_gave(self) -> None:
        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        service.note_rejection("unknown voice 'nope'")
        notice = service.scene().notice
        assert notice == PanelNotice.voxd_rejected("unknown voice 'nope'")
        assert "unknown voice 'nope'" in notice.message

    def test_does_not_re_read_and_keeps_the_last_known_settings(self) -> None:
        """A refusal means voxd answers this session with no -- a confirming
        read would fail the same way, or trade this reason for a generic one."""
        client = _FakeDaemonClient()
        service = _service(client, _FakeStore(_config(voice="roger")))
        service.prefetch()
        reads_before = client.roster_reads

        service.note_rejection("unexpected reply")
        assert client.roster_reads == reads_before
        assert service.scene().state.voice == "roger"


class TestConcurrentApplyEvent:
    def test_overlapping_events_on_different_fields_both_land(self) -> None:
        """A Voice click waits for the in-flight Continuous transaction."""
        store = _FakeStore(_config())
        first_entered = threading.Event()
        release_first = threading.Event()
        second_started = threading.Event()
        batches: list[dict[str, str]] = []

        class _BlockingStore:
            def read(self) -> VoxConfig:
                return store.read()

            def write_fields(
                self,
                updates: dict[str, str],
                *,
                check: Callable[[dict[str, str]], None] | None = None,
            ) -> None:
                if "notify" in updates:
                    batches.append(updates.copy())
                    first_entered.set()
                    release_first.wait(timeout=2)
                store.write_fields(updates, check=check)

        service = _service(_FakeDaemonClient(), _BlockingStore())
        service.prefetch()

        def apply_notify() -> None:
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})

        def apply_speak() -> None:
            second_started.set()
            service.apply_event(PanelTopic.SPEAK, {"value": 0})

        notify_thread = threading.Thread(target=apply_notify)
        notify_thread.start()
        assert first_entered.wait(timeout=2)

        speak_thread = threading.Thread(target=apply_speak)
        speak_thread.start()
        assert second_started.wait(timeout=2)
        # The lock must block the second writer while the first still holds
        # it -- if it raced ahead instead, it would compute from a stale
        # snapshot and its write would be the one to survive, not both.
        speak_thread.join(timeout=0.2)
        assert speak_thread.is_alive(), "a second writer got in mid-update"

        release_first.set()
        notify_thread.join(timeout=2)
        speak_thread.join(timeout=2)

        scene = service.scene()
        assert batches == [{"notify": "c"}]
        assert scene.state.notify == "c"
        assert scene.state.speak == "n"
        assert store.written == {"notify": "c", "speak": "n"}


class TestAcknowledgeAndService:
    async def test_acknowledge_pushes_the_held_scene(self) -> None:
        from punt_lux.applets import ClickLatency

        service = _service(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.acknowledge(cast("LuxClient", rest), ClickLatency("vox-panel"))
        assert len(rest.rendered) == 1

    async def test_service_refreshes_then_pushes(self) -> None:
        from punt_lux.applets import ClickLatency

        store = _FakeStore(_config(voice="aria"))
        held = VoiceTriple("elevenlabs", "", "aria")
        service = _service(_FakeDaemonClient(held=held), store)
        rest = _FakeRest()
        latency: ClickLatency = ClickLatency("vox-panel")
        await service.acknowledge(cast("LuxClient", rest), latency)
        await service.service(cast("LuxClient", rest), latency)
        assert service.scene().state.voice == "aria"
        # The fresh read fills the voice roster, a new combo, so the open panel
        # takes it as a whole tree rather than a patch.
        assert len(rest.rendered) == 2

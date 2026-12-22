"""Tests for :mod:`punt_vox.panel.service`."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, cast, final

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
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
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
    from punt_vox.core.types.vox_config import VoxConfig
    from punt_vox.panel.ports import HubListener


@final
class _FakeDaemonClient:
    """A ``PanelDaemonClient`` double: canned voices, and a raise-toggle synth."""

    def __init__(
        self,
        voices: list[str] | None = None,
        *,
        raise_on_synth: bool = False,
        voices_by_provider: dict[str, list[str]] | None = None,
    ) -> None:
        self._voices = voices if voices is not None else ["aria", "roger"]
        self._voices_by_provider = voices_by_provider or {}
        self._raise_on_synth = raise_on_synth
        self.synth_calls: list[tuple[str, SynthesisSpec | None]] = []
        self.roster_reads = 0
        self.roster_reads_by_provider: list[str | None] = []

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


@final
class _FakeSceneAccessor:
    def __init__(self, outer: _FakeRest) -> None:
        self._outer = outer

    async def show(self, request: RenderRequest | OpError) -> SceneShown | OpError:
        if self._outer._refuse:
            return OpError(code="rejected", reason="no display")
        if isinstance(request, OpError):
            return request
        self._outer.rendered.append(request)
        return cast("SceneShown", Ok())

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        if self._outer._refuse:
            return OpError(code="rejected", reason="no display")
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
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        service.prefetch()
        assert service.scene().state.voice == "roger"

    def test_daemon_unavailable_keeps_the_empty_default(self) -> None:
        class _BrokenClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.prefetch()
        assert service.scene().state.voice == PanelState.empty().voice

    def test_daemon_unavailable_sets_the_notice(self) -> None:
        class _BrokenClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.prefetch()
        assert service.scene().notice == PanelNotice.voxd_unavailable()

    def test_a_real_bug_in_the_roster_read_propagates(self) -> None:
        """Only the voxd-unreachable transient is swallowed -- a protocol bug is not."""

        class _MisbehavingClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "unexpected reply"
                raise VoxdProtocolError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(_MisbehavingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        with pytest.raises(VoxdProtocolError):
            service.prefetch()


class TestApplyEvent:
    @pytest.mark.parametrize(
        ("selection", "notify", "speak"),
        [(0, "n", "n"), (1, "y", "n"), (2, "c", "y")],
        ids=["off", "normal", "continuous"],
    )
    def test_notify_from_chimes_updates_config_and_scene(
        self, tmp_path: Path, selection: int, notify: str, speak: str
    ) -> None:
        store = ConfigStore(tmp_path)
        store.write_fields({"notify": "y", "speak": "n"})
        service = VoxPanelService(_FakeDaemonClient(), store)
        service.prefetch()

        changed = service.apply_event(PanelTopic.NOTIFY, {"value": selection})

        assert changed is ControlPush.REFRESH
        config = store.read()
        scene = service.scene()
        assert (config.notify, config.speak) == (notify, speak)
        assert (scene.state.notify, scene.state.speak) == (notify, speak)

    def test_mic_mode_writes_the_code_and_updates_state(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), (store := _FakeStore(_config())))
        service.apply_event(PanelTopic.MIC_MODE, {"value": 0})
        assert store.written["speak"] == "n"
        assert service.scene().state.speak == "n"

    def test_voice_writes_the_name_and_updates_state(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), (store := _FakeStore(_config())))
        service.prefetch()
        service.apply_event(PanelTopic.VOICE, {"value": 1})
        assert store.written["voice"] == "aria"
        assert service.scene().state.voice == "aria"

    def test_voice_pick_rejects_a_model_changed_on_disk(self, tmp_path: Path) -> None:
        """RejectStaleVoice leaves the saved target and voice unchanged."""
        store = ConfigStore(tmp_path)
        store.write_fields(
            {"provider": "openai", "model": "gpt-4o-mini-tts", "voice": "alloy"}
        )
        service = VoxPanelService(_FakeDaemonClient(["alloy", "marin"]), store)
        service.prefetch()
        store.write_fields({"model": "tts-1", "voice": "alloy"})

        with pytest.raises(ConfigValueError, match="active model changed"):
            service.apply_event(PanelTopic.VOICE, {"value": 2})

        assert store.read().voice == "alloy"

    def test_voice_preview_does_not_write_and_reports_no_repush(self) -> None:
        client = _FakeDaemonClient()
        service = VoxPanelService(client, _FakeStore(_config()))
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
        client = _FakeDaemonClient()
        service = VoxPanelService(client, _FakeStore(_config(voice=None)))
        service.prefetch()
        changed = service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert client.synth_calls == []
        assert changed is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.no_voice_selected()

    def test_voice_preview_after_provider_is_cleared_points_to_provider_menu(
        self, tmp_path: Path
    ) -> None:
        client = _FakeDaemonClient()
        store = ConfigStore(tmp_path)
        store.write_fields({"provider": "elevenlabs", "voice": "roger"})
        service = VoxPanelService(client, store)
        service.prefetch()
        assert service.scene().state.roster == ("aria", "roger")

        store.write_fields({"provider": ""})

        assert service.apply_event(PanelTopic.VOICE_PREVIEW, {}) is ControlPush.REFRESH
        assert client.synth_calls == []
        assert service.scene().notice.message == (
            "⚠ pick a provider from the Provider menu to preview a voice"
        )

    def test_a_heard_preview_clears_a_stale_voxd_warning(self) -> None:
        """Audio the user just heard is proof the warning about voxd is stale.

        The preview is the one action that proves voxd answered, so leaving
        a "voxd is unreachable" line standing after one plays contradicts
        the evidence in the user's ears.
        """
        client = _FakeDaemonClient()
        service = VoxPanelService(client, _FakeStore(_config()))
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
        service = VoxPanelService(client, _FakeStore(_config()))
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
        service = VoxPanelService(
            _FakeDaemonClient(raise_on_synth=True), _FakeStore(_config())
        )
        service.prefetch()
        with caplog.at_level(logging.WARNING, logger="punt_vox.panel.service"):
            service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert [
            r.name for r in caplog.records if "voice preview" in r.getMessage()
        ] == ["punt_vox.panel.service"]

    def test_provider_writes_the_name_and_cascades_model_and_voice(self) -> None:
        """Cascade rule: provider + first-model + first-voice, atomic."""
        service = VoxPanelService(
            _FakeDaemonClient(voices_by_provider={"openai": ["alloy", "nova"]}),
            (store := _FakeStore(_config(provider="elevenlabs", model="eleven_v3"))),
        )
        service.prefetch()
        service.apply_event(PanelTopic.PROVIDER, {"value": 2})  # openai
        assert store.written["provider"] == "openai"
        # Model cascades to MODEL_TABLE.available("openai")[0].
        assert store.written["model"] == "tts-1"
        # Voice cascades to roster[0].
        assert store.written["voice"] == "alloy"
        scene = service.scene()
        assert scene.state.provider == "openai"
        assert scene.state.model == "tts-1"
        assert scene.state.voice == "alloy"

    def test_provider_refetches_roster_and_updates_scene(self) -> None:
        """A provider switch pulls the new roster into the panel scene."""
        client = _FakeDaemonClient(
            voices_by_provider={
                "elevenlabs": ["benno", "aria"],
                "espeak": ["en", "en-us"],
            }
        )
        service = VoxPanelService(
            client,
            _FakeStore(_config(voice="benno", provider="elevenlabs")),
        )
        service.prefetch()
        # espeak has index 4 in PROVIDER_NAMES (elevenlabs, openai, polly, say, espeak).
        service.apply_event(PanelTopic.PROVIDER, {"value": 5})
        scene = service.scene()
        assert scene.state.provider == "espeak"
        assert scene.state.roster == ("en", "en-us")
        # The roster refetch queried voxd for the new provider by name.
        assert "espeak" in client.roster_reads_by_provider

    def test_provider_cascades_voice_to_first_regardless_of_prior_voice(self) -> None:
        """Cascade rule: voice always becomes ``roster[0]``.

        Supersedes the  'clear when absent from roster' behavior with a
        stronger invariant: the new provider's first voice is written every
        time, so a stale voice can never leak past a switch.
        """
        client = _FakeDaemonClient(
            voices_by_provider={
                "elevenlabs": ["benno", "aria"],
                "espeak": ["en", "en-us"],
            }
        )
        service = VoxPanelService(
            client,
            (store := _FakeStore(_config(voice="benno", provider="elevenlabs"))),
        )
        service.prefetch()
        service.apply_event(PanelTopic.PROVIDER, {"value": 5})  # espeak
        assert store.written["voice"] == "en"
        assert service.scene().state.voice == "en"

    def test_provider_cascades_voice_to_first_even_when_prior_is_valid(self) -> None:
        """A voice that happens to exist in the new roster is still overwritten.

        The cascade is deterministic: setting a provider always writes
        ``roster[0]``. This is intentional -- the caller can override with
        a follow-up voice write.
        """
        client = _FakeDaemonClient(
            voices_by_provider={
                "openai": ["alloy", "nova"],
                "say": ["alloy", "samantha"],
            }
        )
        service = VoxPanelService(
            client, (store := _FakeStore(_config(voice="alloy", provider="openai")))
        )
        service.prefetch()
        service.apply_event(PanelTopic.PROVIDER, {"value": 4})  # say
        assert store.written["voice"] == "alloy"  # say roster[0]
        assert service.scene().state.voice == "alloy"

    def test_provider_no_op_when_unchanged_leaves_roster_and_voice_intact(self) -> None:
        """Re-publish of the same provider does not rewrite the disk or drop state."""
        client = _FakeDaemonClient(voices_by_provider={"elevenlabs": ["benno", "aria"]})
        service = VoxPanelService(
            client, (store := _FakeStore(_config(voice="benno", provider="elevenlabs")))
        )
        service.prefetch()
        client.roster_reads_by_provider.clear()
        service.apply_event(PanelTopic.PROVIDER, {"value": 1})  # elevenlabs (same)
        assert "provider" not in store.written
        assert "voice" not in store.written
        # And no wasteful roster refetch for a no-op switch.
        assert client.roster_reads_by_provider == []
        assert service.scene().state.voice == "benno"

    def test_provider_no_op_clearing_a_stale_notice_asks_for_a_repush(self) -> None:
        """Clearing a displayed notice IS a scene change, so it needs a push.

        A re-publish of the already-selected provider writes nothing, but it
        does wipe whatever warning the notice band was showing. Answering
        ``NONE`` there left that wipe stranded in daemon memory: the runner
        pushes nothing, and the display goes on rendering a warning the panel
        no longer holds.
        """
        client = _FakeDaemonClient(voices_by_provider={"elevenlabs": ["benno", "aria"]})
        service = VoxPanelService(
            client, (store := _FakeStore(_config(voice="benno", provider="elevenlabs")))
        )
        service.prefetch()
        service.note_rejection("voxd said no")
        assert service.scene().notice.is_present

        changed = service.apply_event(PanelTopic.PROVIDER, {"value": 1})  # same

        assert changed is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.silent()
        assert "provider" not in store.written

    def test_provider_no_op_over_a_silent_panel_asks_for_nothing(self) -> None:
        """With no notice to clear, the same re-publish really is a no-op."""
        client = _FakeDaemonClient(voices_by_provider={"elevenlabs": ["benno", "aria"]})
        service = VoxPanelService(
            client, (store := _FakeStore(_config(voice="benno", provider="elevenlabs")))
        )
        service.prefetch()
        assert not service.scene().notice.is_present

        changed = service.apply_event(PanelTopic.PROVIDER, {"value": 1})  # same

        assert changed is ControlPush.NONE
        assert "provider" not in store.written

    def test_provider_roster_wire_rejection_surfaces_reason_verbatim(self) -> None:
        """A daemon-sent rejection during a roster fetch shows voxd's reason.

        The panel distinguishes a daemon refusal from a transport failure so a
        healthy daemon is not misreported as unavailable.
        """
        detail = "Unknown provider 'openai'. Available: elevenlabs, say"

        class _RejectingClient:
            call_count = 0

            def voices(self, provider: VoiceTarget) -> list[str]:
                self.call_count += 1
                if self.call_count > 1:  # first call is the prefetch
                    raise VoxdRejectionError(detail)
                return ["benno", "aria"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(
            _RejectingClient(),  # type: ignore[arg-type]
            (store := _FakeStore(_config(voice="benno", provider="elevenlabs"))),
        )
        service.prefetch()
        service.apply_event(PanelTopic.PROVIDER, {"value": 2})  # openai
        assert "provider" not in store.written
        assert "voice" not in store.written
        notice = service.scene().notice
        assert notice == PanelNotice.voxd_rejected(detail)
        assert detail in notice.message

    def test_prefetch_rejected_model_keeps_model_picker_available(self) -> None:
        detail = "Model 'tts-2' is not available for provider 'openai'"

        class _RejectingClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                if provider.model == "tts-2":
                    raise VoxdRejectionError(detail)
                assert provider == VoiceTarget("openai", "gpt-4o-mini-tts")
                return ["alloy", "marin"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        store = _FakeStore(_config(provider="openai", model="tts-2", voice="nova"))
        service = VoxPanelService(_RejectingClient(), store)  # type: ignore[arg-type]
        service.refresh()
        scene = service.scene()
        assert scene.notice == PanelNotice.voxd_rejected(detail)
        assert scene.state.provider == "openai"
        assert scene.state.roster == ()
        model_combo = next(
            element
            for element in scene.render_request().elements
            if element["id"] == scene.roster_combo_id(PanelTopic.MODEL)
        )
        items = model_combo["items"]
        assert isinstance(items, list)
        service.apply_event(PanelTopic.MODEL, {"value": items.index("gpt-4o-mini-tts")})
        assert store.written == {"model": "gpt-4o-mini-tts", "voice": "alloy"}

    @pytest.mark.parametrize("rejected", [False, True])
    def test_refresh_does_not_overwrite_concurrent_model_pick(
        self, rejected: bool
    ) -> None:
        """RejectStaleRefresh preserves the newer model and its roster."""

        class _RacingClient:
            race = False

            def voices(self, target: VoiceTarget) -> list[str]:
                if target.model == "gpt-4o-mini-tts":
                    return ["alloy", "marin"]
                assert target == VoiceTarget("openai", "tts-1")
                if self.race:
                    service.apply_event(PanelTopic.MODEL, {"value": 3})
                    if rejected:
                        raise VoxdRejectionError("old roster refused")
                return ["alloy"]

        client = _RacingClient()
        store = _FakeStore(_config(provider="openai", model="tts-1", voice="alloy"))
        service = VoxPanelService(client, store)  # type: ignore[arg-type]
        service.prefetch()
        client.race = True

        service.refresh()

        assert store.written["model"] == "gpt-4o-mini-tts"
        assert service.scene().state.model == "gpt-4o-mini-tts"
        assert service.scene().state.roster == ("alloy", "marin")

    def test_provider_roster_fetch_error_aborts_the_write(self) -> None:
        """VoxdConnectionError on the roster fetch surfaces a notice, no disk write.

        The panel must not persist a provider whose roster we could not read --
        otherwise the on-disk voice can end up stale against a roster the panel
        never got to compare against.
        """

        class _RosterFailingClient:
            call_count = 0

            def voices(self, provider: VoiceTarget) -> list[str]:
                self.call_count += 1
                if self.call_count > 1:  # first call is the prefetch
                    msg = "voxd unreachable"
                    raise VoxdConnectionError(msg)
                return ["benno", "aria"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        client = _RosterFailingClient()
        service = VoxPanelService(
            client,  # type: ignore[arg-type]
            (store := _FakeStore(_config(voice="benno", provider="elevenlabs"))),
        )
        service.prefetch()
        changed = service.apply_event(PanelTopic.PROVIDER, {"value": 5})  # espeak
        # The widget already applied "espeak" optimistically the instant the
        # click fired; ``_state`` never moved, so only a full reinstall
        # (``ControlPush.CORRECT``) snaps it back -- a ``REFRESH`` diff
        # against the last confirmed render has nothing to patch.
        assert changed is ControlPush.CORRECT
        assert "provider" not in store.written
        assert "voice" not in store.written
        assert service.scene().notice == PanelNotice.voxd_unavailable()
        # Original state is intact -- the failed switch left nothing changed.
        assert service.scene().state.provider == "elevenlabs"
        assert service.scene().state.voice == "benno"

    def test_model_writes_the_name_and_updates_state(self) -> None:
        """PanelSwitchTarget installs the model from the shown target."""
        service = VoxPanelService(
            _FakeDaemonClient(),
            (store := _FakeStore(_config(provider="openai", model="tts-1"))),
        )
        service.prefetch()
        service.apply_event(PanelTopic.MODEL, {"value": 2})  # tts-1-hd
        assert store.written["model"] == "tts-1-hd"
        assert service.scene().state.model == "tts-1-hd"

    @pytest.mark.parametrize(
        ("saved_provider", "saved_model", "saved_voice", "changed"),
        [
            ("polly", None, "Joanna", "provider"),
            ("openai", "tts-1-hd", "nova", "model"),
        ],
    )
    def test_model_pick_rejects_a_target_changed_on_disk(
        self,
        tmp_path: Path,
        saved_provider: str,
        saved_model: str | None,
        saved_voice: str,
        changed: str,
    ) -> None:
        """PanelSwitchTarget cannot write when the expected target is stale."""
        store = ConfigStore(tmp_path)
        store.write_fields(
            {"provider": "openai", "model": "gpt-4o-mini-tts", "voice": "alloy"}
        )
        service = VoxPanelService(_FakeDaemonClient(["alloy"]), store)
        service.prefetch()
        store.write_fields(
            {
                "provider": saved_provider,
                "model": saved_model or "",
                "voice": saved_voice,
            }
        )

        with pytest.raises(ConfigValueError, match=f"active {changed} changed"):
            service.apply_event(PanelTopic.MODEL, {"value": 1})

        after = store.read()
        assert (after.provider, after.model, after.voice) == (
            saved_provider,
            saved_model,
            saved_voice,
        )

    def test_model_click_indexes_past_the_sentinel(self) -> None:
        """The combo always leads with ``(none)``, so 1 is the first model.

        The service resolves the click through the same ``ChoiceList`` the
        scene was rendered from, and that list leads with the sentinel
        whether or not a model is chosen -- so the offset cannot differ
        between the render and the click that answers it.
        """
        service = VoxPanelService(
            _FakeDaemonClient(),
            (store := _FakeStore(_config(provider="openai", model=None))),
        )
        service.prefetch()
        service.apply_event(PanelTopic.MODEL, {"value": 1})
        assert store.written["model"] == "tts-1"

    def test_model_roster_fetch_error_aborts_the_write(self) -> None:
        """VoxdConnectionError on the model-switch roster fetch aborts the commit.

        Mirrors ``test_provider_roster_fetch_error_aborts_the_write``: the
        disk must never land a model whose companion voice we could not
        read, and the widget's optimistic pick needs a full reinstall
        (``ControlPush.CORRECT``), not a diff that finds nothing changed.
        """

        class _RosterFailingClient:
            call_count = 0

            def voices(self, provider: VoiceTarget) -> list[str]:
                self.call_count += 1
                if self.call_count > 1:  # first call is the prefetch
                    msg = "voxd unreachable"
                    raise VoxdConnectionError(msg)
                return ["benno", "aria"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        client = _RosterFailingClient()
        service = VoxPanelService(
            client,  # type: ignore[arg-type]
            (store := _FakeStore(_config(provider="openai"))),
        )
        service.prefetch()
        changed = service.apply_event(PanelTopic.MODEL, {"value": 2})  # tts-1-hd
        assert changed is ControlPush.CORRECT
        assert "model" not in store.written
        assert "voice" not in store.written
        assert service.scene().notice == PanelNotice.voxd_unavailable()

    def test_voice_preview_lets_a_real_bug_propagate(self) -> None:
        """Only the voxd-unreachable transient is swallowed -- a protocol bug is not."""

        class _MisbehavingClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                return ["roger"]

            def synthesize(self, *args: object, **kwargs: object) -> object:
                msg = "unexpected reply"
                raise VoxdProtocolError(msg)

        service = VoxPanelService(_MisbehavingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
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

        service = VoxPanelService(_FakeDaemonClient(), _FailingStore())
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

        service = VoxPanelService(_FakeDaemonClient(), _RefusingStore())
        with pytest.raises(ConfigValueError, match="double-quotes"):
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})

    def test_unknown_topic_is_ignored(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        assert service.apply_event("vox.unknown", {}) is ControlPush.NONE

    @pytest.mark.parametrize("payload", [{}, {"value": "not-an-int"}, {"value": True}])
    def test_missing_or_wrong_typed_value_raises(
        self, payload: dict[str, object]
    ) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        with pytest.raises(TypeError, match="value"):
            service.apply_event(PanelTopic.NOTIFY, payload)


class TestPushScene:
    async def test_a_push_to_a_closed_panel_puts_nothing_on_the_wire(self) -> None:
        # Only the Vox menu click opens the panel; a background push never does.
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.push_scene(cast("LuxClient", rest))
        assert (rest.rendered, rest.patched) == ([], [])

    async def test_install_shows_the_held_scene(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        assert [request.scene_id for request in rest.rendered] == ["vox.panel"]

    async def test_luxd_refusal_is_logged_not_raised(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(
            cast("LuxClient", _FakeRest(refuse=True))
        )  # must not raise

    async def test_a_refusal_closes_the_panel(self) -> None:
        # luxd refusing a patch most often means the scene is gone: the panel
        # stays closed through every later change until the user reopens it.
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(cast("LuxClient", _FakeRest()))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        await service.push_scene(cast("LuxClient", _FakeRest(refuse=True)))

        rest = _FakeRest()
        service.apply_event(PanelTopic.NOTIFY, {"value": 2})
        await service.push_scene(cast("LuxClient", rest))

        assert (rest.rendered, rest.patched) == ([], [])

    async def test_an_absent_luxd_propagates_and_keeps_the_last_landed_render(
        self,
    ) -> None:
        # The outage guard around the caller owns the throttled reporting, so the
        # error has to reach it; the panel steps back to what luxd confirmed and
        # the next push patches against that, never reinstalls.
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        await service.install_scene(cast("LuxClient", _FakeRest()))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        with pytest.raises(HubUnavailableError):
            await service.push_scene(cast("LuxClient", _DownRest()))

        rest = _FakeRest()
        await service.push_scene(cast("LuxClient", rest))

        assert (len(rest.rendered), len(rest.patched)) == (0, 1)

    async def test_polling_stops_after_a_refusal_until_the_menu_reopens(
        self, tmp_path: Path
    ) -> None:
        """PollInactive skips a closed panel until the Vox menu click."""
        store = ConfigStore(tmp_path)
        service = VoxPanelService(_FakeDaemonClient(), store)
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
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        await service.end_scene(cast("LuxClient", rest), "vox.panel")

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
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))
        await service.end_scene(cast("LuxClient", rest), "vox.panel")
        service.apply_event(PanelTopic.NOTIFY, {"value": 2})

        await service.install_scene(cast("LuxClient", rest))

        assert _selected(rest.rendered[-1], "vox.panel.notify") == 2


class TestRefreshDoesNotReinstall:
    async def test_a_second_push_of_a_changed_scene_patches(self) -> None:
        # Every control change must patch, not re-show: a re-show replaces the
        # whole tree under a radio button the user is still clicking.
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        service.apply_event(PanelTopic.NOTIFY, {"value": 1})
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 1  # NOT re-installed
        assert [entry["id"] for entry in rest.patched[0]] == ["vox.panel.notify"]

    async def test_an_unchanged_scene_puts_nothing_on_the_wire(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 1
        assert rest.patched == []

    async def test_a_provider_change_reinstalls_the_model_combo_with_its_selection(
        self,
    ) -> None:
        store = _FakeStore(_config(provider="elevenlabs", model="eleven_flash_v2_5"))
        service = VoxPanelService(_FakeDaemonClient(), store)
        service.refresh()
        rest = _FakeRest()
        await service.install_scene(cast("LuxClient", rest))

        service.apply_event(PanelTopic.PROVIDER, {"value": _openai_index()})
        await service.push_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 2
        assert rest.patched == []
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
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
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

        service = VoxPanelService(_FakeDaemonClient(), _AlwaysFailsToWrite())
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
        service.recover_from_write_failure("notify")

        await service.correct_scene(cast("LuxClient", rest))

        # A full reinstall, not a patch: the corrective render is otherwise
        # byte-identical to the one already pushed -- only the notice moved
        # -- so a diff-based push would find no reason to touch "selected"
        # at all. Only a full install unconditionally reasserts it, snapping
        # the widget back from the "Continuous" it never really landed.
        assert len(rest.rendered) == 2
        assert rest.patched == []
        assert _selected(rest.rendered[1], "vox.panel.notify") == 1

    async def test_a_correction_reinstalls_even_when_nothing_at_all_changed(
        self,
    ) -> None:
        # The malformed-event branch sets no notice and touches no state, so
        # the corrective render is not merely unpatchable -- it is byte-
        # identical to the last one pushed. A diff-based push would plan a
        # ``NoPush`` and put nothing at all on the wire; a correction must
        # still reinstall, because the widget's own guess is still wrong.
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        service.refresh()
        rest = _FakeRest()

        await service.install_scene(cast("LuxClient", rest))
        await service.correct_scene(cast("LuxClient", rest))

        assert len(rest.rendered) == 2
        assert rest.patched == []
        assert _selected(rest.rendered[1], "vox.panel.notify") == 1


class TestRefreshAndRecover:
    def test_refresh_clears_a_stale_notice(self) -> None:
        # synthesize fails (sets the notice) but voices() still works, so a
        # later refresh -- e.g. the next click -- can clear it.
        client = _FakeDaemonClient(raise_on_synth=True)
        service = VoxPanelService(client, _FakeStore(_config()))
        service.prefetch()
        service.apply_event(PanelTopic.VOICE_PREVIEW, {})
        assert service.scene().notice != PanelNotice.silent()

        service.refresh()
        assert service.scene().notice == PanelNotice.silent()

    def test_recover_from_write_failure_resyncs_and_flags_the_scene(self) -> None:
        store = _FakeStore(_config(voice="roger"))
        service = VoxPanelService(_FakeDaemonClient(), store)
        service.recover_from_write_failure("notify")
        scene = service.scene()
        assert scene.state.voice == "roger"  # re-read from the real source of truth
        assert scene.notice == PanelNotice.write_failed("notify")

    def test_recover_from_write_failure_when_resync_also_fails_composes_both(
        self,
    ) -> None:
        """The specific write-failure notice must not be discarded for a
        generic voxd-unavailable one when the confirming resync also fails --
        two unrelated subsystems failed, and the message must say both."""

        class _BrokenClient:
            def voices(self, provider: VoiceTarget) -> list[str]:
                msg = "voxd unreachable"
                raise VoxdConnectionError(msg)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(_BrokenClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.recover_from_write_failure("notify")
        notice = service.scene().notice
        assert notice == PanelNotice.write_failed_and_voxd_unavailable("notify")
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
            def voices(self, provider: VoiceTarget) -> list[str]:
                raise VoxdRejectionError(detail)

            def synthesize(self, *args: object, **kwargs: object) -> object:
                raise NotImplementedError

        service = VoxPanelService(_RejectingClient(), _FakeStore(_config()))  # type: ignore[arg-type]
        service.recover_from_write_failure("notify")
        notice = service.scene().notice
        assert notice == PanelNotice.write_failed_and_voxd_rejected("notify", detail)
        assert "notify" in notice.message
        assert detail in notice.message


class TestNoteRejection:
    def test_flags_the_scene_with_the_reason_voxd_gave(self) -> None:
        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        service.note_rejection("unknown voice 'nope'")
        notice = service.scene().notice
        assert notice == PanelNotice.voxd_rejected("unknown voice 'nope'")
        assert "unknown voice 'nope'" in notice.message

    def test_does_not_re_read_and_keeps_the_last_known_settings(self) -> None:
        """A refusal means voxd answers this session with no -- a confirming
        read would fail the same way, or trade this reason for a generic one."""
        client = _FakeDaemonClient()
        service = VoxPanelService(client, _FakeStore(_config(voice="roger")))
        service.prefetch()
        reads_before = client.roster_reads

        service.note_rejection("unexpected reply")
        assert client.roster_reads == reads_before
        assert service.scene().state.voice == "roger"


class TestConcurrentApplyEvent:
    def test_overlapping_events_on_different_fields_both_land(self) -> None:
        """A Mic Mode click waits for the in-flight Continuous transaction."""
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

        service = VoxPanelService(_FakeDaemonClient(), _BlockingStore())
        service.prefetch()

        def apply_notify() -> None:
            service.apply_event(PanelTopic.NOTIFY, {"value": 2})

        def apply_speak() -> None:
            second_started.set()
            service.apply_event(PanelTopic.MIC_MODE, {"value": 0})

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
        assert batches == [{"notify": "c", "speak": "y"}]
        assert scene.state.notify == "c"
        assert scene.state.speak == "n"
        assert store.written == {"notify": "c", "speak": "n"}


class TestAcknowledgeAndService:
    async def test_acknowledge_pushes_the_held_scene(self) -> None:
        from punt_lux.applets import ClickLatency

        service = VoxPanelService(_FakeDaemonClient(), _FakeStore(_config()))
        rest = _FakeRest()
        await service.acknowledge(cast("LuxClient", rest), ClickLatency("vox-panel"))
        assert len(rest.rendered) == 1

    async def test_service_refreshes_then_pushes(self) -> None:
        from punt_lux.applets import ClickLatency

        store = _FakeStore(_config(voice="aria"))
        service = VoxPanelService(_FakeDaemonClient(), store)
        rest = _FakeRest()
        latency: ClickLatency = ClickLatency("vox-panel")
        await service.acknowledge(cast("LuxClient", rest), latency)
        await service.service(cast("LuxClient", rest), latency)
        assert service.scene().state.voice == "aria"
        # The fresh read fills the voice roster, a new combo, so the open panel
        # takes it as a whole tree rather than a patch.
        assert len(rest.rendered) == 2

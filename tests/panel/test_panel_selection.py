"""The panel's provider, model and voice controls are thin clients of select_voice.

Each control sends one partial request carrying the session's repo root and
redraws from the daemon's reply. None of these tests gives the panel a roster to
validate against or a config file to write: the daemon decides, the panel shows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

import pytest

from punt_vox.core.client_errors import VoxdConnectionError, VoxdRejectionError
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.topics import PanelTopic

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.voice_target import VoiceTarget

_REPO = "/work/repo"
_ELEVEN = VoiceTriple("elevenlabs", "eleven_v3", "matilda")
_OPENAI = VoiceTriple("openai", "tts-1", "alloy")
_ROSTERS: dict[tuple[str, str | None], list[str]] = {
    ("elevenlabs", "eleven_v3"): ["matilda", "roger"],
    ("openai", "tts-1"): ["alloy", "nova"],
    ("openai", "tts-1-hd"): ["alloy", "nova"],
    ("polly", None): ["joanna"],
}


def _reply(
    triple: VoiceTriple | None,
    result: SelectionResult = SelectionResult.ok,
    message: str = "",
    *,
    reselected: bool = False,
) -> VoiceSelection:
    return VoiceSelection(triple, result, reselected, message)


class _NoSettingsClient:
    """A ``PanelDaemonClient`` base whose tests never change notify or speak."""

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        raise AssertionError(f"the panel asked voxd to write {request}")


@final
class _Daemon(_NoSettingsClient):
    """A ``PanelDaemonClient`` double that answers select_voice from a script."""

    def __init__(self, *replies: VoiceSelection | Exception) -> None:
        self._replies = list(replies)
        self.requests: list[SelectionRequest] = []
        self.spoken: list[SynthesisSpec | None] = []
        self.held: VoiceSelection = _reply(_ELEVEN)
        self.roster_fault: Exception | None = None

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if request.is_read:
            return self.held
        self.requests.append(request)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def voices(self, target: VoiceTarget, /) -> list[str]:
        if self.roster_fault is not None:
            raise self.roster_fault
        return _ROSTERS[(target.provider, target.model)]

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        self.spoken.append(spec)
        return {}  # type: ignore[return-value]


@final
class _Store:
    """A ``SettingsStore`` double that fails the test on any write."""

    def read(self) -> VoxConfig:
        return VoxConfig(
            notify="y",
            speak="y",
            vibe_mode="auto",
            voice="matilda",
            provider="elevenlabs",
            model="eleven_v3",
            vibe=None,
            vibe_tags=None,
        )

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        raise AssertionError(f"the panel wrote {updates} for a selection")


def _service(daemon: _Daemon) -> VoxPanelService:
    service = VoxPanelService(daemon, _Store(), _REPO)
    service.prefetch()
    return service


def _provider(name: str) -> dict[str, object]:
    return {"value": PROVIDER_NAMES.index(name) + 1}


class TestRequests:
    def test_provider_sends_one_partial_request_with_the_repo_root(self) -> None:
        daemon = _Daemon(_reply(_OPENAI))
        service = _service(daemon)

        service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        assert [r.to_wire() for r in daemon.requests] == [
            {"type": "select_voice", "provider": "openai", "repo": _REPO}
        ]

    def test_model_sends_one_partial_request_with_the_repo_root(self) -> None:
        daemon = _Daemon(_reply(_ELEVEN))
        service = _service(daemon)

        service.apply_event(PanelTopic.MODEL, {"value": 1})

        assert [r.to_wire() for r in daemon.requests] == [
            {"type": "select_voice", "model": "eleven_v3", "repo": _REPO}
        ]

    def test_voice_sends_one_partial_request_with_the_repo_root(self) -> None:
        daemon = _Daemon(_reply(VoiceTriple("elevenlabs", "eleven_v3", "roger")))
        service = _service(daemon)

        service.apply_event(PanelTopic.VOICE, {"value": 2})

        assert [r.to_wire() for r in daemon.requests] == [
            {"type": "select_voice", "voice": "roger", "repo": _REPO}
        ]

    def test_no_selection_is_ever_written_to_config(self) -> None:
        daemon = _Daemon(_reply(_OPENAI), _reply(_OPENAI), _reply(_OPENAI))
        service = _service(daemon)

        service.apply_event(PanelTopic.PROVIDER, _provider("openai"))
        service.apply_event(PanelTopic.MODEL, {"value": 1})
        service.apply_event(PanelTopic.VOICE, {"value": 1})

        assert len(daemon.requests) == 3  # _Store raises on any write


class TestReply:
    def test_refused_switch_fetches_missing_list_for_available_saved_provider(
        self,
    ) -> None:
        daemon = _Daemon(
            _reply(_ELEVEN, SelectionResult.no_credentials, "OpenAI refused")
        )
        # The initial list failed to load. The saved provider is available
        # again when the user tries a different, uncredentialed provider.
        daemon.roster_fault = VoxdConnectionError("temporary outage")
        service = _service(daemon)
        assert not service.scene().state.roster
        daemon.roster_fault = None

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        scene = service.scene()
        assert push is ControlPush.CORRECT
        assert scene.state.provider == "elevenlabs"
        assert scene.state.voice == "matilda"
        assert scene.state.roster == ("matilda", "roger")
        assert scene.notice == PanelNotice.warning("⚠ OpenAI refused")
        assert len(daemon.requests) == 1
        assert not daemon.spoken

    @pytest.mark.parametrize(
        ("topic", "payload"),
        [
            (PanelTopic.PROVIDER, _provider("elevenlabs")),
            (PanelTopic.MODEL, {"value": 1}),
            (PanelTopic.VOICE, {"value": 2}),
        ],
    )
    def test_missing_credentials_for_saved_provider_disables_cached_list(
        self, topic: PanelTopic, payload: dict[str, object]
    ) -> None:
        daemon = _Daemon(
            _reply(_ELEVEN, SelectionResult.no_credentials, "Restore ElevenLabs")
        )
        service = _service(daemon)
        assert service.scene().state.roster
        daemon.roster_fault = AssertionError("the saved provider is offline")
        assert service.apply_event(topic, payload) is ControlPush.CORRECT
        assert not service.scene().state.roster
        assert service.scene().notice.message == (
            "⚠ Restore ElevenLabs Saved speaker: matilda."
        )

    def test_refused_switch_keeps_the_new_reason_when_saved_choice_is_offline(
        self,
    ) -> None:
        daemon = _Daemon(
            _reply(_ELEVEN, SelectionResult.no_credentials, "OpenAI refused")
        )
        daemon.held = _reply(
            _ELEVEN, SelectionResult.no_credentials, "Restore ElevenLabs"
        )
        daemon.roster_fault = VoxdRejectionError("roster unavailable")
        service = _service(daemon)
        service.apply_event(PanelTopic.PROVIDER, _provider("openai"))
        assert "OpenAI refused" in service.scene().notice.message
        assert "roster unavailable" in service.scene().notice.message
        assert service.scene().state.voice == "matilda"

    def test_saved_offline_choice_is_visible_until_recovery(self) -> None:
        daemon = _Daemon()
        daemon.held = _reply(_OPENAI, SelectionResult.no_credentials, "Restore OpenAI")
        daemon.roster_fault = AssertionError("must not fetch an unavailable roster")
        service = _service(daemon)
        scene = service.scene()
        assert (scene.state.provider, scene.state.model, scene.state.voice) == (
            "openai",
            "tts-1",
            "alloy",
        )
        assert "Restore OpenAI" in scene.notice.message
        assert "alloy" in scene.notice.message
        assert not scene.state.roster
        daemon.roster_fault = None
        daemon.held = _reply(_OPENAI)
        assert service.refresh(external=True)
        assert service.scene().state.roster == ("alloy", "nova")
        assert not service.scene().notice.is_present
        assert not daemon.spoken

    def test_picking_a_provider_shows_the_model_and_voice_the_daemon_chose(
        self,
    ) -> None:
        daemon = _Daemon(_reply(_OPENAI))
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        state = service.scene().state
        assert (state.provider, state.model, state.voice) == (
            "openai",
            "tts-1",
            "alloy",
        )
        assert state.roster == ("alloy", "nova")
        assert push is ControlPush.REFRESH
        assert service.scene().notice == PanelNotice.silent()

    def test_a_modelless_provider_shows_no_model(self) -> None:
        daemon = _Daemon(_reply(VoiceTriple("polly", "", "joanna")))
        service = _service(daemon)

        service.apply_event(PanelTopic.PROVIDER, _provider("polly"))

        state = service.scene().state
        assert (state.provider, state.model, state.voice) == ("polly", None, "joanna")

    def test_the_same_choice_answered_ok_asks_for_nothing(self) -> None:
        daemon = _Daemon(_reply(_ELEVEN))
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("elevenlabs"))

        assert push is ControlPush.NONE

    @pytest.mark.parametrize(
        ("result", "message"),
        [
            (SelectionResult.no_credentials, "openai has no API key"),
            (SelectionResult.empty_roster, "openai tts-1 has no voices"),
            (SelectionResult.unknown_model, "model nope is not an openai model"),
            (SelectionResult.unknown_voice, "voice nope is not in the roster"),
        ],
    )
    def test_a_refusal_keeps_the_held_triple_and_shows_the_daemons_message(
        self, result: SelectionResult, message: str
    ) -> None:
        daemon = _Daemon(_reply(_ELEVEN, result, message))
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        state = service.scene().state
        assert (state.provider, state.model, state.voice) == (
            "elevenlabs",
            "eleven_v3",
            "matilda",
        )
        assert push is ControlPush.CORRECT
        assert service.scene().notice == PanelNotice.warning(f"⚠ {message}")

    def test_a_refusal_without_a_message_still_says_what_happened(self) -> None:
        daemon = _Daemon(_reply(_ELEVEN, SelectionResult.no_credentials))
        service = _service(daemon)

        service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        notice = service.scene().notice
        assert notice.is_present
        assert "noCredentials" in notice.message

    def test_nothing_usable_clears_the_choice_and_says_so(self) -> None:
        daemon = _Daemon(
            _reply(
                None,
                SelectionResult.nothing_usable,
                "no voice available: set a provider's credentials",
            )
        )
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        state = service.scene().state
        assert (state.provider, state.model, state.voice, state.roster) == (
            None,
            None,
            None,
            (),
        )
        assert push is ControlPush.CORRECT
        assert "no voice available" in service.scene().notice.message

    def test_reselected_shows_the_new_triple_and_why(self) -> None:
        daemon = _Daemon(
            _reply(
                _OPENAI,
                SelectionResult.reselected,
                "elevenlabs lost its credentials; using openai",
                reselected=True,
            )
        )
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        assert service.scene().state.provider == "openai"
        assert push is ControlPush.CORRECT
        assert "lost its credentials" in service.scene().notice.message


class TestDaemonFaults:
    def test_a_daemon_that_is_down_keeps_the_held_choice_and_says_so(self) -> None:
        daemon = _Daemon(VoxdConnectionError("down"))
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        assert service.scene().state.provider == "elevenlabs"
        assert push is ControlPush.CORRECT
        assert service.scene().notice == PanelNotice.voxd_unavailable()

    def test_a_rejected_request_shows_the_reason_verbatim(self) -> None:
        daemon = _Daemon(VoxdRejectionError("repo must be absolute"))
        service = _service(daemon)

        push = service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        assert push is ControlPush.CORRECT
        assert service.scene().notice == PanelNotice.voxd_rejected(
            "repo must be absolute"
        )


class TestFeed:
    """What the panel shows comes from the daemon's choice, never from config."""

    def test_a_refresh_shows_the_choice_the_daemon_holds(self) -> None:
        daemon = _Daemon()
        daemon.held = _reply(_OPENAI)
        service = _service(daemon)

        state = service.scene().state
        assert (state.provider, state.model, state.voice) == (
            "openai",
            "tts-1",
            "alloy",
        )
        assert state.roster == ("alloy", "nova")
        assert [r.to_wire() for r in daemon.requests] == []  # reads are not picks

    def test_a_refresh_follows_a_change_made_elsewhere(self) -> None:
        daemon = _Daemon()
        service = _service(daemon)
        daemon.held = _reply(_OPENAI)

        service.refresh()

        assert service.scene().state.provider == "openai"

    def test_a_refresh_with_nothing_usable_clears_the_choice_and_says_why(
        self,
    ) -> None:
        daemon = _Daemon()
        service = _service(daemon)
        daemon.held = _reply(None, SelectionResult.nothing_usable, "no voice available")

        service.refresh()

        assert service.scene().state.provider is None
        assert "no voice available" in service.scene().notice.message

    def test_a_preview_speaks_in_the_provider_and_model_on_screen(self) -> None:
        daemon = _Daemon()
        daemon.held = _reply(_OPENAI)  # the store's config says elevenlabs
        service = _service(daemon)

        service.apply_event(PanelTopic.VOICE_PREVIEW, {})

        assert [(s.provider, s.model, s.voice) for s in daemon.spoken if s] == [
            ("openai", "tts-1", "alloy")
        ]


class TestRosterIsOnlyDisplayData:
    """The voices listing draws the voice list; it never decides a selection."""

    def test_a_voice_the_roster_lacks_is_still_shown_as_the_daemon_chose_it(
        self,
    ) -> None:
        daemon = _Daemon()
        daemon.held = _reply(VoiceTriple("openai", "tts-1", "ghost"))  # not in roster
        service = _service(daemon)

        state = service.scene().state

        assert (state.provider, state.model, state.voice) == (
            "openai",
            "tts-1",
            "ghost",
        )
        assert state.roster == ("alloy", "nova")

    def test_a_roster_that_cannot_be_read_still_shows_the_daemons_choice(self) -> None:
        daemon = _Daemon(_reply(_OPENAI))
        service = _service(daemon)
        daemon.roster_fault = VoxdConnectionError("voxd gone")

        service.apply_event(PanelTopic.PROVIDER, _provider("openai"))

        state = service.scene().state
        assert (state.provider, state.model, state.voice) == (
            "openai",
            "tts-1",
            "alloy",
        )
        assert state.roster == ()

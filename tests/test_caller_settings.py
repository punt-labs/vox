"""CallerSettings reads the calling session's settings from voxd on every call."""

from __future__ import annotations

from unittest.mock import MagicMock

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.vibe_state import VibeState
from punt_vox.mcp.caller_settings import CallerSettings
from punt_vox.mcp.current_caller import CurrentCaller


def _named() -> CurrentCaller:
    caller = CurrentCaller()
    named = {"session_id": "s1", "agent_id": "42", "cwd": "/work/a"}
    caller.admit({"_caller": named})
    return caller


def _holding(view: SessionView) -> MagicMock:
    client = MagicMock()
    client.session_view.return_value = view
    return client


def test_it_asks_for_the_calling_session_where_it_works() -> None:
    client = _holding(SessionView())
    CallerSettings(client.session_view, _named()).view()
    client.session_view.assert_called_once_with(ViewRequest("/work/a", "s1"))


def test_speech_takes_the_sessions_tags_unless_the_call_has_its_own() -> None:
    client = _holding(SessionView(vibe=VibeState(tags="[calm]")))
    settings = CallerSettings(client.session_view, _named())
    assert settings.stamped(SynthesisSpec()).vibe_tags == "[calm]"
    assert settings.stamped(SynthesisSpec(vibe_tags="[warm]")).vibe_tags == "[warm]"


def test_speech_goes_on_without_tags_when_voxd_cannot_answer() -> None:
    client = MagicMock()
    client.session_view.side_effect = VoxdConnectionError("refused")
    settings = CallerSettings(client.session_view, _named())
    assert settings.stamped(SynthesisSpec(voice="roger")).vibe_tags is None


def test_status_names_the_file_voxd_could_not_read() -> None:
    client = _holding(SessionView(unreadable="/r/vox.md"))
    fields = CallerSettings(client.session_view, _named()).fields()
    assert fields["settings_unreadable"] == "/r/vox.md"
    assert "session_unidentified" not in fields

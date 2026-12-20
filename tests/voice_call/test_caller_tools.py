"""The call's tools that answer the caller without touching a worker."""

from __future__ import annotations

from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.session_history import NO_HISTORY


def test_operations_name_the_four_caller_tools() -> None:
    assert set(CallerTools().operations()) == {
        "search_web",
        "read_docs",
        "note_handoff",
        "session_history",
    }


def test_defaults_stand_for_a_call_with_none_of_them() -> None:
    tools = CallerTools()
    assert tools.history is NO_HISTORY
    assert tools.retired() == []


def test_two_default_calls_never_share_a_note_tool() -> None:
    assert CallerTools().notes is not CallerTools().notes


def test_a_request_outside_the_notes_keys_on_its_arguments() -> None:
    arguments: dict[str, object] = {"query": "q"}
    assert CallerTools().request("search_web", arguments) == (arguments, arguments)

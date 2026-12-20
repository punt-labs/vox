"""HookRedaction hides credential-shaped values at every depth of a payload."""

from __future__ import annotations

from punt_vox.core.hook_context_event import HookRedaction


def test_credential_keys_are_redacted_in_any_spelling() -> None:
    payload: dict[str, object] = {
        "api_key": "k",
        "Access-Key": "a",
        "session_id": "s1",
    }
    assert HookRedaction(payload).cleaned() == {
        "api_key": "[redacted]",
        "Access-Key": "[redacted]",
        "session_id": "s1",
    }


def test_nested_objects_and_arrays_are_redacted() -> None:
    payload: dict[str, object] = {
        "tool_input": {"headers": [{"authorization": "Bearer x"}, {"ok": 1}]},
    }
    assert HookRedaction(payload).cleaned() == {
        "tool_input": {"headers": [{"authorization": "[redacted]"}, {"ok": 1}]},
    }


def test_the_payload_itself_is_left_unchanged() -> None:
    payload: dict[str, object] = {"password": "p"}
    HookRedaction(payload).cleaned()
    assert payload == {"password": "p"}

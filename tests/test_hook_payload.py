"""Tests for the typed hook payloads in plugins/claude_code/hook_payload.py."""

from __future__ import annotations

import logging

import pytest

from punt_vox.plugins.claude_code.hook_payload import (
    NotificationPayload,
    StopPayload,
)

# ---------------------------------------------------------------------------
# StopPayload
# ---------------------------------------------------------------------------


class TestStopPayload:
    def test_stop_hook_active_true(self) -> None:
        result = StopPayload.parse({"stop_hook_active": True})
        assert result.stop_hook_active is True

    def test_stop_hook_active_false(self) -> None:
        result = StopPayload.parse({"stop_hook_active": False})
        assert result.stop_hook_active is False

    def test_stop_hook_active_missing_defaults_false(self) -> None:
        result = StopPayload.parse({})
        assert result.stop_hook_active is False

    def test_stop_hook_active_truthy_string_rejected(self) -> None:
        # "false" is truthy under bool() — must be rejected under the narrowed check
        result = StopPayload.parse({"stop_hook_active": "false"})
        assert result.stop_hook_active is False

    def test_stop_hook_active_integer_one_accepted(self) -> None:
        result = StopPayload.parse({"stop_hook_active": 1})
        assert result.stop_hook_active is True

    def test_stop_hook_active_integer_zero_rejected(self) -> None:
        result = StopPayload.parse({"stop_hook_active": 0})
        assert result.stop_hook_active is False

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            ({"agent_id": "a"}, True),
            ({"agent_id": ""}, False),
            ({"agent_id": None}, False),
            ({}, False),
            ({"agent_id": "   "}, False),
            ({"agent_id": "\t\n"}, False),
        ],
    )
    def test_is_subagent_from_agent_id(
        self, data: dict[str, object], expected: bool
    ) -> None:
        assert StopPayload.parse(data).is_subagent is expected

    @pytest.mark.parametrize("bad", [7, {"k": "v"}, ["a"], 0, False])
    def test_non_string_agent_id_counts_as_subagent(self, bad: object) -> None:
        # A present, non-None, non-string id is a malformed subagent marker;
        # treating it as the main thread would speak a summary for a subagent.
        assert StopPayload.parse({"agent_id": bad}).is_subagent is True

    @pytest.mark.parametrize("bad", [7, {"k": "v"}, ["a"]])
    def test_non_string_agent_id_warns_with_type_only(
        self, bad: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            StopPayload.parse({"agent_id": bad})
        messages = [r.getMessage() for r in caplog.records]
        assert any(
            "agent_id" in m and type(bad).__name__ in m and str(bad) not in m
            for m in messages
        )

    def test_string_agent_id_does_not_warn(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            StopPayload.parse({"agent_id": "a", "agent_type": "worker"})
        assert caplog.records == []

    def test_agent_id_and_type_are_kept(self) -> None:
        result = StopPayload.parse({"agent_id": "a1", "agent_type": "worker"})
        assert (result.agent_id, result.agent_type) == ("a1", "worker")

    def test_agent_fields_default_empty(self) -> None:
        result = StopPayload.parse({})
        assert (result.agent_id, result.agent_type) == ("", "")

    @pytest.mark.parametrize("bad", ["false", 3.5, [True]])
    def test_stop_hook_active_wrong_type_warns(
        self, bad: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            StopPayload.parse({"stop_hook_active": bad})
        messages = [r.getMessage() for r in caplog.records]
        assert any(
            "stop_hook_active" in m and type(bad).__name__ in m and str(bad) not in m
            for m in messages
        )

    @pytest.mark.parametrize("ok", [True, False, 0, 1])
    def test_stop_hook_active_valid_type_does_not_warn(
        self, ok: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            StopPayload.parse({"stop_hook_active": ok})
        assert caplog.records == []


# ---------------------------------------------------------------------------
# NotificationPayload
# ---------------------------------------------------------------------------


class TestNotificationPayload:
    def test_notification_type_and_message_as_strings(self) -> None:
        data: dict[str, object] = {
            "notification_type": "permission_prompt",
            "message": "Needs your attention",
        }
        result = NotificationPayload.parse(data)
        assert result.notification_type == "permission_prompt"
        assert result.message == "Needs your attention"

    def test_notification_type_non_string_defaults(self) -> None:
        result = NotificationPayload.parse({"notification_type": 99, "message": "hi"})
        assert result.notification_type == "unknown"

    def test_message_non_string_defaults(self) -> None:
        result = NotificationPayload.parse(
            {"notification_type": "idle_prompt", "message": ["oops"]}
        )
        assert result.message == "Needs your attention"

    def test_notification_type_absent_defaults(self) -> None:
        result = NotificationPayload.parse({"message": "hi"})
        assert result.notification_type == "unknown"

    def test_message_absent_defaults(self) -> None:
        result = NotificationPayload.parse({"notification_type": "permission_prompt"})
        assert result.message == "Needs your attention"

    @pytest.mark.parametrize("key", ["notification_type", "message"])
    def test_wrong_type_text_warns_with_key_and_type_only(
        self, key: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            NotificationPayload.parse({key: ["secret-value"]})
        messages = [r.getMessage() for r in caplog.records]
        assert any(
            key in m and "list" in m and "secret-value" not in m for m in messages
        )

    def test_absent_text_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.hook_envelope"):
            NotificationPayload.parse({})
        assert caplog.records == []


# ---------------------------------------------------------------------------
# cwd carried on every payload kind
# ---------------------------------------------------------------------------


class TestPayloadCwd:
    """The session cwd is parsed onto every payload kind uniformly."""

    def test_stop_cwd_present(self) -> None:
        result = StopPayload.parse({"cwd": "/Users/me/Coding/punt-labs/vox"})
        assert result.cwd == "/Users/me/Coding/punt-labs/vox"

    def test_notification_cwd_present(self) -> None:
        result = NotificationPayload.parse({"cwd": "/Users/me/Coding/punt-labs/vox"})
        assert result.cwd == "/Users/me/Coding/punt-labs/vox"

    def test_stop_cwd_absent_is_none(self) -> None:
        assert StopPayload.parse({}).cwd is None

    def test_notification_cwd_absent_is_none(self) -> None:
        assert NotificationPayload.parse({}).cwd is None

    def test_cwd_non_string_is_none(self) -> None:
        # A non-string cwd (e.g. an int) is malformed — None, not a guess.
        assert StopPayload.parse({"cwd": 123}).cwd is None

    def test_cwd_empty_string_is_none(self) -> None:
        assert StopPayload.parse({"cwd": ""}).cwd is None

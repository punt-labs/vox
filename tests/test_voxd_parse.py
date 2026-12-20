"""Tests for punt_vox.daemon._parse -- wire-frame helpers (parse + safe_send)."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.websockets import WebSocketDisconnect

from punt_vox.daemon._parse import WireMessage, safe_send

_LOGGER = "punt_vox.daemon._parse"


class TestParseOptionalStr:
    """WireMessage.optional_str rejects a non-string wire value at the boundary."""

    def test_absent_key_is_none(self) -> None:
        assert WireMessage({}).optional_str("ref") is None

    def test_json_null_is_none(self) -> None:
        assert WireMessage({"ref": None}).optional_str("ref") is None

    def test_empty_string_is_none(self) -> None:
        assert WireMessage({"ref": ""}).optional_str("ref") is None

    def test_string_value_passes_through(self) -> None:
        assert WireMessage({"ref": "take-1.mp3"}).optional_str("ref") == "take-1.mp3"

    def test_non_string_rejected(self) -> None:
        # A number would once have coerced to "5"; now it is a malformed frame.
        with pytest.raises(ValueError, match="ref must be a string, got int"):
            WireMessage({"ref": 5}).optional_str("ref")

    def test_bool_rejected(self) -> None:
        with pytest.raises(ValueError, match="album must be a string, got bool"):
            WireMessage({"album": True}).optional_str("album")


class TestParseRequiredStr:
    """WireMessage.required_str rejects a non-string; absent/null yields ""."""

    def test_absent_key_is_empty(self) -> None:
        assert WireMessage({}).required_str("text") == ""

    def test_json_null_is_empty(self) -> None:
        assert WireMessage({"text": None}).required_str("text") == ""

    def test_empty_string_preserved(self) -> None:
        assert WireMessage({"text": ""}).required_str("text") == ""

    def test_string_value_passes_through(self) -> None:
        assert WireMessage({"text": "hello"}).required_str("text") == "hello"

    def test_non_string_rejected(self) -> None:
        # A number would once have coerced to "123"; now it is a malformed frame.
        with pytest.raises(ValueError, match="text must be a string, got int"):
            WireMessage({"text": 123}).required_str("text")


class TestParsePresentStr:
    """WireMessage.present_str rejects a non-string; keeps "" distinct from absence."""

    def test_absent_key_is_none(self) -> None:
        assert WireMessage({}).present_str("name") is None

    def test_json_null_is_none(self) -> None:
        assert WireMessage({"name": None}).present_str("name") is None

    def test_empty_string_preserved_not_collapsed(self) -> None:
        # Unlike WireMessage.optional_str, an explicit "" is kept (a rejectable value),
        # not collapsed to None (absence, which would content-address).
        assert WireMessage({"name": ""}).present_str("name") == ""

    def test_string_value_passes_through(self) -> None:
        assert WireMessage({"name": "take-1.mp3"}).present_str("name") == "take-1.mp3"

    def test_non_string_rejected(self) -> None:
        with pytest.raises(ValueError, match="name must be a string, got int"):
            WireMessage({"name": 123}).present_str("name")


class TestSafeSend:
    """safe_send never lets a client disconnect escape, and logs with context."""

    def test_delivered_returns_true(self) -> None:
        ws = MagicMock()
        ws.send_json = AsyncMock()
        assert asyncio.run(safe_send(ws, {"type": "done", "id": "r1"})) is True

    def test_disconnect_drop_log_carries_frame_context(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A dropped reply is debug-logged with the frame's type and id, no raise."""
        ws = MagicMock()
        ws.send_json = AsyncMock(side_effect=WebSocketDisconnect())

        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            delivered = asyncio.run(
                safe_send(ws, {"type": "audio", "id": "r1", "name": "x.mp3"})
            )

        assert delivered is False  # a normal disconnect is a quiet end, not a raise
        assert "audio" in caplog.text  # which frame
        assert "r1" in caplog.text  # which request
        assert "x.mp3" in caplog.text  # which recording

    def test_runtime_error_drop_log_carries_frame_context(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ws = MagicMock()
        ws.send_json = AsyncMock(side_effect=RuntimeError("socket closed"))

        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            delivered = asyncio.run(safe_send(ws, {"type": "bytes", "ref": "y.mp3"}))

        assert delivered is False
        assert "bytes" in caplog.text
        assert "y.mp3" in caplog.text
        assert "socket closed" in caplog.text

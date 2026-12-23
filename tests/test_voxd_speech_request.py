"""Tests for shared daemon speech request parsing."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest
from _speech_defaults import held_defaults

from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.daemon.speech_request import SpeechRequest

if TYPE_CHECKING:
    from starlette.websockets import WebSocket


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("rate", 0, "rate must be greater than 0, got 0"),
        ("rate", -10, "rate must be greater than 0, got -10"),
        ("stability", 1.5, "stability must be between 0.0 and 1.0, got 1.5"),
    ],
)
def test_rejects_invalid_spec_field(field: str, value: float, message: str) -> None:
    msg: dict[str, object] = {
        "id": "1",
        "text": "hello",
        "provider": "espeak",
        field: value,
    }
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        SpeechRequest.from_msg(msg, MagicMock())


class _Ws:
    """Collect what a request sends on a websocket."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)

    def socket(self) -> WebSocket:
        return cast("WebSocket", self)

    def types(self) -> list[object]:
        return [frame["type"] for frame in self.sent]


def test_from_msg_reads_the_once_window() -> None:
    msg: dict[str, object] = {"id": "a", "text": "hi", "once": 5}
    assert SpeechRequest.from_msg(msg, MagicMock()).once == 5


def test_from_msg_defaults_the_once_window_to_zero() -> None:
    msg: dict[str, object] = {"id": "a", "text": "hi"}
    assert SpeechRequest.from_msg(msg, MagicMock()).once == 0


@pytest.mark.asyncio
async def test_parsed_answers_a_malformed_request_with_an_error() -> None:
    ws = _Ws()
    req = await SpeechRequest.parsed({"id": "a", "text": " "}, ws.socket())
    assert req is None
    assert ws.types() == ["error"]


@pytest.mark.asyncio
async def test_filled_takes_an_unset_provider_from_the_held_choice() -> None:
    ws = _Ws()
    req = await SpeechRequest.parsed({"id": "a", "text": "hi"}, ws.socket())
    assert req is not None
    filled = await req.filled(held_defaults(VoiceTriple("polly", "", "")))
    assert filled is not None
    assert filled.spec.provider == "polly"


@pytest.mark.asyncio
async def test_filled_answers_an_error_when_no_provider_is_usable() -> None:
    ws = _Ws()
    req = await SpeechRequest.parsed(
        {"id": "a", "text": "hi", "provider": "espeak"}, ws.socket()
    )
    assert req is not None
    assert await req.filled(held_defaults(None)) is None
    assert ws.types() == ["error"]


@pytest.mark.asyncio
async def test_a_non_integer_once_on_synthesize_is_answered_with_an_error() -> None:
    ws = _Ws()
    msg: dict[str, object] = {"id": "a", "text": "hi", "once": "soon"}
    assert await SpeechRequest.parsed(msg, ws.socket()) is None
    assert ws.types() == ["error"]


def test_a_non_integer_once_on_record_is_now_rejected_not_ignored() -> None:
    """Record shares ``from_msg``, which parses ``once``: a bad value is refused.

    Before ``once`` moved onto the request only synthesize read it, so a record
    message carrying a non-integer ``once`` was accepted.
    """
    msg: dict[str, object] = {"id": "a", "text": "hi", "once": "soon"}
    with pytest.raises(ValueError, match="soon"):
        SpeechRequest.from_msg(msg, MagicMock())

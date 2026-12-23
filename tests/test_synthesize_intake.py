"""The synthesize intake parses, then fills, and answers the client on failure."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from _speech_defaults import held_defaults

from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.daemon.synthesize_intake import SynthesizeIntake

if TYPE_CHECKING:
    from starlette.websockets import WebSocket


class _Ws:
    """Collect what the intake sends on a websocket."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)

    def socket(self) -> WebSocket:
        return cast("WebSocket", self)


@pytest.mark.asyncio
async def test_parsed_returns_the_request_and_its_once_window() -> None:
    ws = _Ws()
    req = await SynthesizeIntake.parsed(
        {"id": "a", "text": "hi", "once": 5}, ws.socket()
    )
    assert req is not None
    assert (req.text, req.once, ws.sent) == ("hi", 5, [])


@pytest.mark.asyncio
async def test_parsed_defaults_the_once_window_to_zero() -> None:
    req = await SynthesizeIntake.parsed({"id": "a", "text": "hi"}, _Ws().socket())
    assert req is not None
    assert req.once == 0


@pytest.mark.asyncio
async def test_parsed_answers_a_malformed_request_with_an_error() -> None:
    ws = _Ws()
    req = await SynthesizeIntake.parsed({"id": "a", "text": " "}, ws.socket())
    assert req is None
    assert [frame["type"] for frame in ws.sent] == ["error"]


@pytest.mark.asyncio
async def test_filled_takes_an_unset_provider_from_the_held_choice() -> None:
    ws = _Ws()
    parsed = await SynthesizeIntake.parsed({"id": "a", "text": "hi"}, ws.socket())
    assert parsed is not None
    req = await SynthesizeIntake(held_defaults(VoiceTriple("polly", "", ""))).filled(
        parsed
    )
    assert req is not None
    assert req.spec.provider == "polly"


@pytest.mark.asyncio
async def test_filled_answers_an_error_when_no_provider_is_usable() -> None:
    ws = _Ws()
    parsed = await SynthesizeIntake.parsed(
        {"id": "a", "text": "hi", "provider": "espeak"}, ws.socket()
    )
    assert parsed is not None
    assert await SynthesizeIntake(held_defaults(None)).filled(parsed) is None
    assert [frame["type"] for frame in ws.sent] == ["error"]

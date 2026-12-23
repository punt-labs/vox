"""The select_voice client call: one partial choice out, the whole choice back."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from punt_vox.client.vox_client import VoxClient
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import SelectionResult, VoiceTriple

_AUTH_VALUE = "tok"

_REPLY: dict[str, object] = {
    "type": "voice_selection",
    "provider": "polly",
    "model": "",
    "voice": "joanna",
    "result": "ok",
    "reselected": False,
    "message": "",
}


def _client(reply: dict[str, object]) -> tuple[VoxClient, AsyncMock]:
    ws = AsyncMock()
    ws.transport = MagicMock()
    ws.recv = AsyncMock(return_value=json.dumps(reply))
    client = VoxClient(port=8421, token=_AUTH_VALUE)
    client._transport._ws = ws  # pyright: ignore[reportPrivateUsage]
    return client, ws


async def test_select_voice_sends_the_one_named_field() -> None:
    client, ws = _client(_REPLY)

    selection = await client.select_voice(SelectionRequest(provider="polly"))

    sent = json.loads(ws.send.call_args.args[0])
    assert sent["type"] == "select_voice"
    assert sent["provider"] == "polly"
    assert "model" not in sent
    assert "voice" not in sent
    assert selection.triple == VoiceTriple("polly", "", "joanna")
    assert selection.result is SelectionResult.ok


async def test_select_voice_with_no_field_reads_the_choice() -> None:
    client, ws = _client(_REPLY)

    await client.select_voice(SelectionRequest())

    sent = json.loads(ws.send.call_args.args[0])
    assert not {"provider", "model", "voice"} & sent.keys()


async def test_select_voice_malformed_reply_is_a_protocol_error() -> None:
    client, _ = _client({**_REPLY, "result": "maybe"})

    with pytest.raises(VoxdProtocolError, match="malformed reply"):
        await client.select_voice(SelectionRequest())


async def test_select_voice_sends_the_repo_it_acts_for() -> None:
    client, ws = _client(_REPLY)

    await client.select_voice(SelectionRequest(repo="/work/a", voice="joanna"))

    sent = json.loads(ws.send.call_args.args[0])
    assert sent["repo"] == "/work/a"
    assert sent["voice"] == "joanna"


async def test_select_voice_without_a_repo_sends_none() -> None:
    client, ws = _client(_REPLY)

    await client.select_voice(SelectionRequest(voice="joanna"))

    assert "repo" not in json.loads(ws.send.call_args.args[0])

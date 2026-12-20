"""Tests for :class:`CommandChannel`: one session-free command and its reply."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from punt_vox.client.command import CommandChannel
from punt_vox.client.transport import VoxdTransport
from punt_vox.core.client_errors import VoxdProtocolError


def _transport(reply: dict[str, object]) -> AsyncMock:
    transport = AsyncMock(spec=VoxdTransport)
    transport.send_and_recv.return_value = reply
    return transport


@pytest.mark.asyncio
async def test_send_stamps_type_and_a_fresh_id_and_carries_the_fields() -> None:
    transport = _transport({"type": "cache_status"})

    reply = await CommandChannel(transport).send("rec_remove", ref="a.mp3")

    assert reply == {"type": "cache_status"}
    (msg,) = transport.send_and_recv.await_args.args
    assert msg["type"] == "rec_remove"
    assert msg["ref"] == "a.mp3"
    assert isinstance(msg["id"], str)
    assert len(msg["id"]) == 12


@pytest.mark.asyncio
async def test_two_sends_carry_different_ids() -> None:
    transport = _transport({})
    channel = CommandChannel(transport)

    await channel.send("cache_clear")
    await channel.send("cache_clear")

    ids = [call.args[0]["id"] for call in transport.send_and_recv.await_args_list]
    assert ids[0] != ids[1]


@pytest.mark.asyncio
async def test_send_bounds_the_exchange() -> None:
    transport = _transport({})

    await CommandChannel(transport).send("cache_clear")

    assert transport.send_and_recv.await_args.kwargs == {"timeout": 5.0}


def test_guard_turns_a_parse_failure_into_a_protocol_error() -> None:
    with (
        pytest.raises(VoxdProtocolError, match="malformed reply from voxd: no id"),
        CommandChannel.guard(),
    ):
        raise ValueError("no id")


def test_guard_lets_other_errors_through() -> None:
    with pytest.raises(KeyError), CommandChannel.guard():
        raise KeyError("x")

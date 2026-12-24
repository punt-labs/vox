"""Tests for :class:`CommandChannel`: one session-free command and its reply."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from punt_vox.client.command import CommandChannel
from punt_vox.client.transport import VoxdTransport
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest

_NUDGE = NudgeRequest(repo="/work/repo", session="s")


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


@pytest.mark.asyncio
async def test_settings_sends_one_setting_and_reads_what_was_written() -> None:
    transport = _transport({"type": "session_settings", "notify": "y", "speak": "y"})

    reply = await CommandChannel(transport).settings(
        SettingsRequest(repo="/work/repo", notify="y")
    )

    assert reply == SettingsReply(notify="y", speak="y")
    (msg,) = transport.send_and_recv.await_args.args
    assert msg["type"] == "session_settings"
    assert msg["repo"] == "/work/repo"
    assert msg["notify"] == "y"
    assert "speak" not in msg


@pytest.mark.asyncio
async def test_settings_returns_a_refusal_as_an_error_reply() -> None:
    transport = _transport({"type": "session_settings", "error": "vox.md unreadable"})

    reply = await CommandChannel(transport).settings(
        SettingsRequest(repo="/work/repo", speak="n")
    )

    assert reply == SettingsReply(error="vox.md unreadable")


@pytest.mark.asyncio
async def test_settings_rejects_a_malformed_reply() -> None:
    transport = _transport({"type": "session_settings", "notify": 5})

    with pytest.raises(VoxdProtocolError):
        await CommandChannel(transport).settings(
            SettingsRequest(repo="/work/repo", notify="y")
        )


@pytest.mark.asyncio
async def test_nudge_sends_the_repo_once_and_reads_the_count() -> None:
    answer = NudgeReply(mode="auto", before=4, turns=0, due=True)
    transport = _transport(answer.to_wire())

    reply = await CommandChannel(transport).nudge(_NUDGE)

    assert reply == answer
    transport.send_and_recv.assert_awaited_once()
    (msg,) = transport.send_and_recv.await_args.args
    assert (msg["type"], msg["repo"], msg["reset"]) == (
        "vibe_nudge",
        "/work/repo",
        False,
    )


@pytest.mark.asyncio
async def test_view_names_the_session_and_reads_the_settings() -> None:
    answer = SessionView(notify="c")
    transport = _transport(answer.to_wire())

    reply = await CommandChannel(transport).view(ViewRequest("/work/repo", "s"))

    assert reply == answer
    (msg,) = transport.send_and_recv.await_args.args
    assert (msg["type"], msg["repo"], msg["session"]) == (
        "session_view",
        "/work/repo",
        "s",
    )


@pytest.mark.asyncio
async def test_view_rejects_a_malformed_reply() -> None:
    transport = _transport({"type": "session_view", "notify": "c"})
    with pytest.raises(VoxdProtocolError):
        await CommandChannel(transport).view(ViewRequest("/work/repo"))


@pytest.mark.asyncio
async def test_nudge_rejects_a_malformed_reply() -> None:
    transport = _transport({"type": "vibe_nudge", "mode": "auto"})
    with pytest.raises(VoxdProtocolError):
        await CommandChannel(transport).nudge(_NUDGE)

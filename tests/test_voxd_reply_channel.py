"""Tests for :class:`punt_vox.daemon.reply_channel.ReplyChannel`."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final
from unittest.mock import MagicMock

from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from punt_vox.daemon.reply_channel import ReplyChannel


@final
class _RecordingChannel:
    """A reply channel that records what it was asked to send."""

    __slots__ = ("_faults", "_sent")
    _sent: list[dict[str, object]]
    _faults: list[BaseException]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._sent = []
        self._faults = []
        return self

    @property
    def request_id(self) -> str:
        return "r1"

    @property
    def sent(self) -> list[dict[str, object]]:
        return self._sent

    @property
    def faults(self) -> list[BaseException]:
        return self._faults

    async def send(self, payload: dict[str, object]) -> bool:
        self._sent.append(payload)
        return True

    async def fault(self, fault: BaseException) -> bool:
        self._faults.append(fault)
        return True


async def _reply_through(channel: ReplyChannel) -> bool:
    """Drive *channel* the way a store handler does: a frame, then a fault."""
    await channel.send({"type": "chunk", "for": channel.request_id})
    return await channel.fault(OSError("disk full"))


def test_wire_reply_is_a_reply_channel() -> None:
    # The assignment is the check: mypy and pyright reject it if WireReply
    # stops satisfying the protocol the fetch handler is typed against.
    channel: ReplyChannel = WireReply(MagicMock(), "r1")
    assert channel.request_id == "r1"


def test_a_reply_channel_receives_frames_and_faults() -> None:
    channel = _RecordingChannel()
    assert asyncio.run(_reply_through(channel)) is True
    assert channel.sent == [{"type": "chunk", "for": "r1"}]
    assert [str(f) for f in channel.faults] == ["disk full"]

"""Tests for ``WorkerRequests`` -- worker RPCs, each within its time budget."""

from __future__ import annotations

from typing import Self, final

import pytest

from punt_vox.cli.commands.worker_requests import WorkerRequests
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.worker_deadlines import WorkerDeadlines


@final
class _ScriptedRpc:
    """Answers every request with one payload and records what was sent."""

    __slots__ = ("_reply", "sent")
    _reply: object
    sent: list[tuple[str, float, dict[str, object]]]

    def __new__(cls, reply: object) -> Self:
        self = super().__new__(cls)
        self._reply = reply
        self.sent = []
        return self

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        self.sent.append((operation, timeout, fields))
        return self._reply


@pytest.mark.parametrize(
    ("operation", "budget"),
    [
        ("start", WorkerDeadlines.START),
        ("retire", WorkerDeadlines.RETIRE),
        ("list", WorkerDeadlines.CONTROL),
        ("steer", WorkerDeadlines.CONTROL),
    ],
)
async def test_each_operation_is_sent_within_its_budget(
    operation: str, budget: int
) -> None:
    rpc = _ScriptedRpc({"ok": True})
    reply = await WorkerRequests(rpc).request(operation, worker="w-1", force=True)
    assert reply == {"ok": True}
    assert rpc.sent == [(operation, budget, {"worker": "w-1", "force": True})]


def test_a_paths_reply_becomes_strings() -> None:
    assert WorkerRequests.paths(["/a", 2]) == ["/a", "2"]


def test_an_empty_paths_reply_is_an_empty_list() -> None:
    assert WorkerRequests.paths([]) == []


@pytest.mark.parametrize("reply", [{"paths": []}, "/a", None])
def test_a_paths_reply_that_is_not_a_list_is_a_protocol_error(reply: object) -> None:
    with pytest.raises(VoxdProtocolError, match="expected a list of paths"):
        WorkerRequests.paths(reply)

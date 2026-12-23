"""Tests for ``DaemonRpc`` -- the request the call commands send through."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.cli.commands.voice_call_control import CallControl
from punt_vox.client.daemon_control import DaemonControl

if TYPE_CHECKING:
    from punt_vox.cli.commands.daemon_rpc import DaemonRpc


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


def test_the_production_control_meets_the_contract() -> None:
    rpc: DaemonRpc = DaemonControl("call")
    assert callable(rpc.request)


async def test_call_control_sends_through_the_injected_rpc() -> None:
    rpc = _ScriptedRpc({"state": "idle"})
    view = await CallControl(rpc).request("status")
    assert view.state == "idle"
    assert rpc.sent == [("status", 30.0, {})]


async def test_a_handoff_names_its_call() -> None:
    rpc = _ScriptedRpc({"notes": []})
    assert await CallControl(rpc).handoff("call-1") == {"notes": []}
    assert rpc.sent == [("handoff", 30.0, {"call_id": "call-1"})]

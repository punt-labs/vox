"""CallLimit reads a call_start request's max_duration, or refuses it."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.voice_call.call_limit import CallLimit

from ._call_rpc import call_rpc
from .fakes import FakePlayback, FakeWorkers
from .test_call import _handlers

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("msg", "seconds"),
    [({}, None), ({"max_duration": 5}, 5.0), ({"max_duration": 0.5}, 0.5)],
)
def test_the_limit_reads_the_requests_seconds(
    msg: dict[str, object], seconds: float | None
) -> None:
    assert CallLimit.from_wire(msg).seconds == seconds


@pytest.mark.parametrize("huge", [10**400, -(10**400)])
def test_an_integer_beyond_the_float_range_is_refused_as_a_value_error(
    huge: int,
) -> None:
    with pytest.raises(ValueError, match="max_duration"):
        CallLimit.from_wire({"max_duration": huge})


@pytest.mark.parametrize(
    "bad", [0, -5, "soon", True, 86_401, float("nan"), 10**400, float("inf")]
)
async def test_an_unusable_max_duration_refuses_the_call(
    tmp_path: Path, bad: object
) -> None:
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path)
    reply = await call_rpc(
        handlers, {"type": "call_start", "script": [], "max_duration": bad}
    )
    assert "max_duration" in str(reply["message"]), reply
    assert (await call_rpc(handlers, {"type": "call_status"}))["result"] == {
        "state": "idle"
    }

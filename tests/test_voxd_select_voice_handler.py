"""The select_voice wire op: one partial choice in, the whole choice out."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from _voice_catalogue import FakeCatalogue

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.daemon.voice_selection.handler import SelectVoiceHandler
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket


@final
class _Ws:
    __slots__ = ("_sent",)
    _sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._sent = []
        return self

    @property
    def sent(self) -> list[dict[str, object]]:
        return self._sent

    async def send_json(self, data: dict[str, object]) -> None:
        self._sent.append(data)


def _handler(
    tmp_path: Path, catalogue: FakeCatalogue | None = None
) -> SelectVoiceHandler:
    selector = VoiceSelector(
        catalogue or FakeCatalogue(),
        SelectionStore(tmp_path / "selection.json"),
    )
    return SelectVoiceHandler(selector)


def _call(handler: SelectVoiceHandler, msg: dict[str, object]) -> dict[str, object]:
    ws = _Ws()
    asyncio.run(handler(msg, cast("WebSocket", ws)))
    (reply,) = ws.sent
    return reply


def test_select_voice_rpc_replies_with_the_whole_triple(tmp_path: Path) -> None:
    reply = _call(
        _handler(tmp_path), {"type": "select_voice", "id": "s1", "voice": "roger"}
    )

    assert reply["type"] == "voice_selection"
    assert reply["id"] == "s1"
    selection = VoiceSelection.from_wire(JsonObject.coerce(reply, "reply"))
    assert selection.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert selection.result is SelectionResult.ok


def test_select_voice_rpc_refusal_is_a_reply_with_the_held_triple(
    tmp_path: Path,
) -> None:
    reply = _call(
        _handler(tmp_path), {"type": "select_voice", "id": "s2", "model": "v9"}
    )

    assert reply["type"] == "voice_selection"
    assert reply["result"] == "unknownModel"
    assert (reply["provider"], reply["model"], reply["voice"]) == (
        "elevenlabs",
        "v3",
        "matilda",
    )


def test_select_voice_rpc_nothing_usable_carries_no_triple(tmp_path: Path) -> None:
    reply = _call(
        _handler(tmp_path, FakeCatalogue(set())), {"type": "select_voice", "id": "s3"}
    )

    assert reply["result"] == "nothingUsable"
    assert not {"provider", "model", "voice"} & reply.keys()


def test_select_voice_rpc_rejects_two_fields(tmp_path: Path) -> None:
    reply = _call(
        _handler(tmp_path),
        {"type": "select_voice", "id": "s4", "provider": "polly", "voice": "joanna"},
    )

    assert reply["type"] == "error"
    assert "at most one" in str(reply["message"])


def test_select_voice_rpc_rejects_an_unknown_provider(tmp_path: Path) -> None:
    reply = _call(
        _handler(tmp_path), {"type": "select_voice", "id": "s5", "provider": "nowhere"}
    )

    assert reply["type"] == "error"
    assert "Unknown provider" in str(reply["message"])


def test_select_voice_rpc_keeps_one_choice_per_repo(tmp_path: Path) -> None:
    handler = _handler(tmp_path)
    _call(
        handler,
        {"type": "select_voice", "id": "r1", "repo": "/work/a", "provider": "polly"},
    )

    in_repo = _call(handler, {"type": "select_voice", "id": "r2", "repo": "/work/a"})
    machine = _call(handler, {"type": "select_voice", "id": "r3"})

    assert in_repo["provider"] == "polly"
    assert machine["provider"] == "elevenlabs"


def test_select_voice_rpc_rejects_an_empty_repo(tmp_path: Path) -> None:
    reply = _call(_handler(tmp_path), {"type": "select_voice", "id": "r4", "repo": ""})

    assert reply["type"] == "error"
    assert "repo must not be empty" in str(reply["message"])


@pytest.mark.parametrize("fault", [ValueError("down"), LookupError("gone")])
def test_select_voice_rpc_roster_fetch_failure_is_a_fault(
    tmp_path: Path, fault: Exception
) -> None:
    """A failed roster fetch is the daemon's fault: no client text, no rejection."""
    catalogue = FakeCatalogue()
    catalogue.fail_roster("elevenlabs", "v3", fault)

    reply = _call(_handler(tmp_path, catalogue), {"type": "select_voice", "id": "f1"})

    assert reply == {"type": "error", "message": "operation failed", "id": "f1"}


@pytest.mark.parametrize("field", ["provider", "model", "voice"])
def test_select_voice_rpc_rejects_a_non_string_field(
    tmp_path: Path, field: str
) -> None:
    reply = _call(_handler(tmp_path), {"type": "select_voice", "id": "s6", field: 7})

    assert reply["type"] == "error"
    assert f"{field} must be a string" in str(reply["message"])


def test_voice_selection_wire_round_trips_a_whole_reply() -> None:
    sent = VoiceSelection(
        triple=VoiceTriple("polly", "", "joanna"),
        result=SelectionResult.reselected,
        reselected=True,
        message="",
    )

    assert VoiceSelection.from_wire(JsonObject.coerce(sent.to_wire(), "reply")) == sent


def test_voice_selection_wire_rejects_an_unknown_result_code() -> None:
    frame = {"result": "maybe", "reselected": False, "message": ""}

    with pytest.raises(ValueError, match="maybe"):
        VoiceSelection.from_wire(JsonObject.coerce(frame, "reply"))

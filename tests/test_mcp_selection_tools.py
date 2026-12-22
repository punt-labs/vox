"""The MCP tools provider, model and voice are thin clients of ``select_voice``.

Each tool builds one partial request, sends it with the repo root, and returns
the daemon's reply: the whole triple and the result code. A fake daemon client
records the requests and answers with a scripted reply.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.mcp.switches import ModelTool, ProviderTool, VoiceTool

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync_protocol import SyncClient

_TRIPLE = VoiceTriple("elevenlabs", "eleven_v3", "matilda")
_REPO = "/work/repo"


@final
class _FakeDaemon:
    """A daemon client that answers ``select_voice`` with one scripted reply."""

    __slots__ = ("down", "reply", "requests", "roster", "targets")

    down: bool
    reply: VoiceSelection
    requests: list[SelectionRequest]
    roster: list[str]
    targets: list[VoiceTarget]

    def __new__(cls, reply: VoiceSelection, *, down: bool = False) -> Self:
        self = super().__new__(cls)
        self.reply = reply
        self.down = down
        self.requests = []
        self.targets = []
        self.roster = ["matilda", "roger"]
        return self

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        if self.down:
            msg = "voxd is not running"
            raise VoxdConnectionError(msg)
        self.requests.append(request)
        return self.reply

    def voices(self, target: VoiceTarget) -> list[str]:
        self.targets.append(target)
        return self.roster


def _reply(
    result: SelectionResult = SelectionResult.ok,
    triple: VoiceTriple | None = _TRIPLE,
    message: str = "",
    *,
    reselected: bool = False,
) -> VoiceSelection:
    return VoiceSelection(triple, result, reselected, message)


def _tools(
    daemon: _FakeDaemon, repo: Path | None = Path(_REPO)
) -> tuple[ModelTool, ProviderTool, VoiceTool]:
    factory = cast("Callable[[], SyncClient]", lambda: daemon)

    def root() -> Path | None:
        return repo

    return (
        ModelTool(factory, root),
        ProviderTool(factory, root),
        VoiceTool(factory, root),
    )


# --- the request each tool builds --------------------------------------------


def test_provider_sends_one_provider_request_with_the_repo_root() -> None:
    daemon = _FakeDaemon(_reply())
    _tools(daemon)[1].dispatch("polly")
    assert daemon.requests == [SelectionRequest(provider="polly", repo=_REPO)]


def test_model_sends_one_model_request_with_the_repo_root() -> None:
    daemon = _FakeDaemon(_reply())
    _tools(daemon)[0].dispatch("v3")
    assert daemon.requests == [SelectionRequest(model="v3", repo=_REPO)]


def test_voice_sends_one_voice_request_and_strips_the_sigil() -> None:
    daemon = _FakeDaemon(_reply())
    _tools(daemon)[2].dispatch("@roger")
    assert daemon.requests == [SelectionRequest(voice="roger", repo=_REPO)]


def test_a_blank_voice_is_refused_without_asking_the_daemon() -> None:
    daemon = _FakeDaemon(_reply())
    out = json.loads(_tools(daemon)[2].dispatch("@"))
    assert out == {"error": "voice name is empty"}
    assert daemon.requests == []


def test_outside_a_repo_the_request_names_no_repo() -> None:
    daemon = _FakeDaemon(_reply())
    _tools(daemon, repo=None)[1].dispatch("say")
    assert daemon.requests == [SelectionRequest(provider="say")]


# --- what each tool returns: the triple and the result code -------------------


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
@pytest.mark.parametrize(
    "result", [SelectionResult.ok, SelectionResult.reselected], ids=str
)
def test_success_returns_the_whole_triple_and_the_code(
    index: int, result: SelectionResult
) -> None:
    is_reselected = result is SelectionResult.reselected
    daemon = _FakeDaemon(_reply(result, reselected=is_reselected))
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out == {
        "provider": "elevenlabs",
        "model": "eleven_v3",
        "voice": "matilda",
        "result": result.value,
        "reselected": is_reselected,
        "message": "",
    }


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
def test_an_ok_reply_carries_the_daemon_notice_in_its_message(index: int) -> None:
    daemon = _FakeDaemon(_reply(SelectionResult.ok, message="voice changed too"))
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out["result"] == "ok"
    assert out["message"] == "voice changed too"


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
@pytest.mark.parametrize(
    "result",
    [
        SelectionResult.no_credentials,
        SelectionResult.empty_roster,
        SelectionResult.unknown_model,
        SelectionResult.unknown_voice,
    ],
    ids=str,
)
def test_a_refusal_is_an_error_envelope_with_the_held_triple(
    index: int, result: SelectionResult
) -> None:
    daemon = _FakeDaemon(_reply(result, message="refused: because"))
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out["error"] == "refused: because"
    assert out["result"] == result.value
    assert out["voice"] == "matilda"


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
def test_nothing_usable_is_an_error_with_no_triple(index: int) -> None:
    daemon = _FakeDaemon(
        _reply(SelectionResult.nothing_usable, None, "no voice available")
    )
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out == {
        "error": "no voice available",
        "result": "nothingUsable",
        "reselected": False,
        "message": "no voice available",
    }


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
def test_a_refusal_without_a_message_still_names_the_code(index: int) -> None:
    daemon = _FakeDaemon(_reply(SelectionResult.unknown_voice))
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out["error"] == "selection refused: unknownVoice"


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
def test_a_down_daemon_is_an_error_envelope(index: int) -> None:
    daemon = _FakeDaemon(_reply(), down=True)
    out = json.loads(_tools(daemon)[index].dispatch("polly"))
    assert out == {"error": "voxd is not running"}


# --- listing with no argument --------------------------------------------------


def test_provider_lists_the_providers_and_marks_the_held_one() -> None:
    daemon = _FakeDaemon(_reply())
    out = json.loads(_tools(daemon)[1].dispatch())
    assert out["current"] == "elevenlabs"
    assert "polly" in out["available"]
    assert daemon.requests == [SelectionRequest(repo=_REPO)]


def test_model_lists_the_held_providers_models() -> None:
    daemon = _FakeDaemon(_reply())
    out = json.loads(_tools(daemon)[0].dispatch())
    assert out["current"] == "eleven_v3"
    assert "eleven_v3" in out["available"]


def test_model_lists_nothing_for_a_modelless_provider() -> None:
    daemon = _FakeDaemon(_reply(triple=VoiceTriple("polly", "", "joanna")))
    out = json.loads(_tools(daemon)[0].dispatch())
    assert out["available"] == []


def test_voice_lists_the_roster_of_the_held_choice() -> None:
    daemon = _FakeDaemon(_reply())
    out = json.loads(_tools(daemon)[2].dispatch())
    assert out["provider"] == "elevenlabs"
    assert out["current"] == "matilda"
    assert out["available"] == ["matilda", "roger"]
    assert daemon.targets == [VoiceTarget("elevenlabs", "eleven_v3")]


def test_voice_features_only_advertised_voices_of_the_held_provider() -> None:
    daemon = _FakeDaemon(_reply())
    daemon.roster = ["matilda", "not-featured"]
    out = json.loads(_tools(daemon)[2].dispatch())
    assert [entry["name"] for entry in out["featured"]] == ["matilda"]
    assert out["featured"][0]["blurb"]


def test_voice_features_nothing_for_a_provider_without_blurbs() -> None:
    daemon = _FakeDaemon(_reply(triple=VoiceTriple("espeak", "", "matilda")))
    daemon.roster = ["matilda"]
    out = json.loads(_tools(daemon)[2].dispatch())
    assert out["featured"] == []


@pytest.mark.parametrize("index", [0, 1, 2], ids=["model", "provider", "voice"])
def test_listing_nothing_usable_is_an_error(index: int) -> None:
    daemon = _FakeDaemon(
        _reply(SelectionResult.nothing_usable, None, "no voice available")
    )
    out = json.loads(_tools(daemon)[index].dispatch())
    assert out["error"] == "no voice available"

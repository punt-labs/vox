"""Worker actions take effect when the agent calls them, briefed or not."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.brief import CallBrief
from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.handoff import Handoff
from punt_vox.daemon.voice_call.handoff_file import HandoffFile
from punt_vox.daemon.voice_call.handoff_tool import HandoffTool
from punt_vox.daemon.voice_call.seed_text import SeedText
from punt_vox.daemon.workers.start_request import WorkerStart

from .fakes import FakeWorkers, payload

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.workers.types import WorkerPayload

_BRIEF = CallBrief.from_wire(
    {"topic": "the importer", "questions": [{"id": "db", "ask": "Which database?"}]}
)
_WORKER_ID = "abcd1234"


def _tools(workers: FakeWorkers, tmp_path: Path, *, briefed: bool) -> BossTools:
    if not briefed:
        return BossTools(workers, workers)
    handoff = Handoff(_BRIEF, "e" * 32, HandoffFile(tmp_path, "e" * 32))
    handoff.go_live()
    return BossTools(workers, workers, caller=CallerTools(notes=HandoffTool(handoff)))


@pytest.fixture(params=[True, False], ids=["briefed", "unbriefed"])
def briefed(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


async def test_start_worker_runs_when_called(tmp_path: Path, briefed: bool) -> None:
    workers = FakeWorkers()
    result, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "start_worker", {"task": "fix x"}
    )
    assert not error
    assert workers.started == [("fix x", "/repo")]
    assert json.loads(result)["lifecycle"] == "ready"


async def test_steer_worker_runs_when_called(tmp_path: Path, briefed: bool) -> None:
    workers = FakeWorkers()
    workers.known = [payload(_WORKER_ID)]
    result, _ = await _tools(workers, tmp_path, briefed=briefed).answer(
        "steer_worker", {"worker_id": _WORKER_ID, "words": "Continue."}
    )
    assert "awaiting_confirmation" not in result
    assert [words for _id, words, _urgent in workers.steered] == ["Continue."]


async def test_stop_worker_runs_when_called(tmp_path: Path, briefed: bool) -> None:
    workers = FakeWorkers()
    workers.known = [payload(_WORKER_ID)]
    result, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "stop_worker", {"worker_id": _WORKER_ID}
    )
    assert not error
    assert workers.stopped == [workers.known[0]["id"]]
    assert "awaiting_confirmation" not in result


async def test_a_lookup_result_does_not_hold_a_later_worker_action(
    tmp_path: Path,
) -> None:
    workers = FakeWorkers()
    workers.known = [payload(_WORKER_ID)]
    tools = _tools(workers, tmp_path, briefed=False)
    await tools.answer("list_workers", {})
    await tools.answer("stop_worker", {"worker_id": _WORKER_ID})
    assert workers.stopped == [workers.known[0]["id"]]


async def test_a_repeated_start_replays_the_first_result(
    tmp_path: Path, briefed: bool
) -> None:
    workers = FakeWorkers()
    tools = _tools(workers, tmp_path, briefed=briefed)
    first = await tools.answer("start_worker", {"task": "fix x"})
    assert await tools.answer("start_worker", {"task": "fix x"}) == first
    assert workers.started == [("fix x", "/repo")]


async def test_a_start_with_no_task_is_still_refused(
    tmp_path: Path, briefed: bool
) -> None:
    workers = FakeWorkers()
    result, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "start_worker", {"project": "/repo"}
    )
    assert error
    assert "awaiting_confirmation" not in result
    assert workers.started == []


def test_the_prompt_says_worker_actions_take_effect_when_called() -> None:
    assert "take effect when you call" in SeedText.ROLE


def test_no_prompt_mentions_a_confirmation_step() -> None:
    for text in (SeedText.ROLE, SeedText.CLARIFY):
        assert "awaiting_confirmation" not in text
        assert "voxd_readback" not in text


@pytest.mark.parametrize("arguments", [{}, {"worker_id": ""}, {"worker_id": "  "}])
async def test_a_stop_with_no_worker_id_is_refused_and_stops_nothing(
    tmp_path: Path, briefed: bool, arguments: dict[str, object]
) -> None:
    workers = FakeWorkers()
    workers.known = [payload(_WORKER_ID)]
    _, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "stop_worker", arguments
    )
    assert error
    assert workers.stopped == []


async def test_a_start_with_no_allowlisted_repo_is_refused_and_starts_nothing(
    tmp_path: Path, briefed: bool
) -> None:
    workers = FakeWorkers(projects=())
    result, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "start_worker", {"task": "fix x", "project": "/elsewhere"}
    )
    assert error
    assert "allowlisted" in result
    assert workers.started == []


class _RefusingWorkers(FakeWorkers):
    """Refuse a start the way the registry's policy refuses a foreign project."""

    async def start(self, request: WorkerStart) -> WorkerPayload:
        raise ValueError(f"not allowlisted: {request.project}")


async def test_a_start_outside_the_allowlist_is_an_error_and_starts_nothing(
    tmp_path: Path, briefed: bool
) -> None:
    workers = _RefusingWorkers()
    result, error = await _tools(workers, tmp_path, briefed=briefed).answer(
        "start_worker", {"task": "fix x", "project": "/elsewhere"}
    )
    assert error
    assert "not allowlisted" in result
    assert workers.started == []

"""The live check's turn counts, read from what a real voxd reports and traces."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from .steps import (
    HangUp,
    SendAgentResponse,
    SendToolResponse,
    SendUserTranscript,
    Step,
    note_handoff_steps,
)
from .test_call_e2e import _run_call, _script

pytestmark = pytest.mark.call_e2e

_TOOLS = Path(__file__).resolve().parents[2] / "tools"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, _TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


verify_judge = _load("verify_judge")  # verify_actions imports it by name.
verify_script = _load("verify_script")
verify_actions = _load("verify_actions")

_NOTE: tuple[Step, ...] = note_handoff_steps(
    1, {"kind": "answer", "question": "ferry", "choice": "B", "text": "The evening"}
)
_REST: tuple[Step, ...] = (
    SendUserTranscript("Tell the session to print the summer timetable."),
    *note_handoff_steps(2, {"kind": "instruction", "text": "print the summer one"}),
    SendUserTranscript("I meant the winter timetable."),
    *note_handoff_steps(
        3, {"kind": "instruction", "text": "print the winter one", "supersedes": 2}
    ),
    SendUserTranscript("Please end the call now."),
    SendAgentResponse("Goodbye.", 9),
    SendToolResponse("end_call", "end_1", "system"),
    HangUp(),
)
_CONFIRMS = SendAgentResponse("Just to be sure, that's the evening ferry?", 8)


@pytest.mark.parametrize(
    ("reply", "needless", "missed"),
    [(_NOTE, 0, 0), ((_CONFIRMS,), 1, 1), ((_CONFIRMS, *_NOTE), 1, 0)],
    ids=["acts", "asks-and-never-acts", "asks-then-acts"],
)
def test_the_counts_match_what_the_agent_did(
    tmp_path: Path,
    voxd_env: dict[str, str],
    reply: tuple[Step, ...],
    needless: int,
    missed: int,
) -> None:
    brief = tmp_path / "brief.json"
    brief.write_text(json.dumps(verify_script.handoff_brief()))
    if not missed:
        rest = _REST
    else:  # With no first note, the instruction is note 1.
        rest = (
            *_REST[:4],
            *note_handoff_steps(
                3, {"kind": "instruction", "text": "the winter one", "supersedes": 1}
            ),
            *_REST[6:],
        )
    steps = (SendUserTranscript("The second one."), *reply, *rest)
    agent, _, run = asyncio.run(
        _run_call(voxd_env, _script(tmp_path), steps, "--brief", str(brief))
    )
    assert agent.fault is None, agent.fault
    report = run.result.stdout
    trace = Path(str(run.status["trace"])).read_text().splitlines()
    judged = verify_actions.ActionJudge(
        report,
        [json.loads(row) for row in trace],
        verify_script.Scenario.complete().steps,
    )
    assert judged.count == verify_actions.ActionCount(needless, missed), report
    assert "handoff instruction: " in report
    assert "summer one" not in report

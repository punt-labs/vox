"""A briefed ``vox call`` through a real voxd: its notes come back as a handoff."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import cast

import pytest

from .fake_agent import FakeConvAIAgent
from .fake_rest import FakeConvAIRest
from .steps import (
    HangUp,
    SendAgentResponse,
    SendToolResponse,
    SendUserTranscript,
    Step,
    note_handoff_steps,
)
from .test_call_e2e import (
    _AGENT_ENDS_STEPS,
    _daemon,
    _daemon_log,
    _run_call,
    _script,
    _trace_events,
    _vox,
)

pytestmark = pytest.mark.call_e2e

# A string the fake agent never speaks: it can only come from the brief itself.
_MARKER = "zyxw-4711-background"
_BRIEF: dict[str, object] = {
    "topic": "the harbor ferry timetable",
    "background": f"Notes for the call. {_MARKER}",
    "questions": [
        {
            "id": "ferry",
            "ask": "Which ferry should the timetable list first?",
            "options": [
                {"id": "A", "text": "The morning ferry"},
                {"id": "B", "text": "The evening ferry"},
            ],
        },
        {"id": "fare", "ask": "What should the fare be?"},
    ],
}
_ANSWER: dict[str, object] = {
    "kind": "answer",
    "question": "ferry",
    "choice": "B",
    "text": "The evening ferry, please",
}
_READ_BACK = (
    "Record this answer for the session: The evening ferry, please. "
    "Say yes to record it."
)
_FIRST_ANSWER: tuple[Step, ...] = (
    SendUserTranscript("the second one"),
    *note_handoff_steps(1, _ANSWER, said=_READ_BACK),
)
_FARE: dict[str, object] = {
    "kind": "answer",
    "question": "fare",
    "text": "Two dollars",
}
_COMPLETE_STEPS: tuple[Step, ...] = (
    *_FIRST_ANSWER,
    SendUserTranscript("two dollars"),
    *note_handoff_steps(
        2,
        _FARE,
        said="Record this answer for the session: Two dollars. Say yes to record it.",
    ),
    SendAgentResponse("Goodbye for now.", 9),
    SendToolResponse("end_call", "end_1", "system"),
    HangUp(),
)
_PARTIAL_STEPS: tuple[Step, ...] = (*_FIRST_ANSWER, HangUp())


def _brief_file(tmp_path: Path) -> Path:
    path = tmp_path / "brief.json"
    path.write_text(json.dumps(_BRIEF), encoding="utf-8")
    return path


def _lines(report: str) -> list[str]:
    return report.splitlines()


def _handoff_files(env: dict[str, str]) -> list[Path]:
    return list(Path(env["HOME"]).rglob("call-*.handoff.json"))


def test_the_agent_ending_a_fully_answered_briefed_call_reports_complete(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, rest, run = asyncio.run(
        _run_call(
            voxd_env,
            _script(tmp_path),
            _COMPLETE_STEPS,
            "--brief",
            str(_brief_file(tmp_path)),
        )
    )
    report = run.result.stdout + run.result.stderr

    assert agent.fault is None, agent.fault
    assert agent.cut_short is None, agent.cut_short
    assert rest.errors == []
    assert run.result.returncode == 0, report
    lines = _lines(report)
    call_id = lines[0].removeprefix("call: ")
    assert lines[0].startswith("call: ") and len(call_id) == 32, lines[0]
    assert lines[1].startswith("brief: ") and "2 questions sent" in lines[1], lines[1]
    assert lines[-3:] == [
        "handoff: complete",
        "handoff answer ferry [B] The evening ferry, please",
        "handoff answer fare Two dollars",
    ], lines[-6:]
    handoff = cast("dict[str, object]", run.status["handoff"])
    assert handoff["status"] == "complete", handoff
    assert handoff["partial_reason"] is None, handoff


def test_the_brief_is_in_the_session_start_prompt_and_the_opener_names_the_topic(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, _, _ = asyncio.run(
        _run_call(
            voxd_env,
            _script(tmp_path),
            _COMPLETE_STEPS,
            "--brief",
            str(_brief_file(tmp_path)),
        )
    )
    override = json.dumps(agent.initiation["conversation_config_override"])
    assert _MARKER in override
    assert "harbor ferry timetable" in override
    first = cast(
        "dict[str, dict[str, object]]", agent.initiation["conversation_config_override"]
    )["agent"]["first_message"]
    assert "harbor ferry timetable" in str(first)


def test_the_brief_is_not_in_the_trace_the_log_or_the_handoff_file(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    _, _, run = asyncio.run(
        _run_call(
            voxd_env,
            _script(tmp_path),
            _COMPLETE_STEPS,
            "--brief",
            str(_brief_file(tmp_path)),
        )
    )
    report = run.result.stdout + run.result.stderr
    trace = Path(str(run.status["trace"]))
    assert _MARKER not in trace.read_text()
    assert _MARKER not in _daemon_log(voxd_env)
    files = _handoff_files(voxd_env)
    assert len(files) == 1, files
    assert _MARKER not in files[0].read_text()
    assert _MARKER not in report
    # The note's words are in the handoff block only, never in a tool line.
    assert "tool: note_handoff({})" in report
    assert "Two dollars" not in "\n".join(
        x for x in report.splitlines() if x.startswith("tool:")
    )


def test_a_peer_hang_up_after_one_note_reports_partial_and_lists_the_unasked_questions(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, _, run = asyncio.run(
        _run_call(
            voxd_env,
            _script(tmp_path),
            _PARTIAL_STEPS,
            "--brief",
            str(_brief_file(tmp_path)),
        )
    )
    report = run.result.stdout + run.result.stderr

    assert agent.fault is None, agent.fault
    assert run.result.returncode == 0, report
    lines = _lines(report)
    assert any(x.startswith("handoff: partial (") for x in lines), lines[-8:]
    assert "handoff answer ferry [B] The evening ferry, please" in lines
    assert "handoff unresolved fare (not discussed): What should the fare be?" in lines
    assert "handoff: complete" not in lines
    handoff = cast("dict[str, object]", run.status["handoff"])
    assert handoff["status"] == "partial", handoff
    assert "fare" in str(handoff["partial_reason"]) or "hung up" in str(
        handoff["partial_reason"]
    )


def test_a_call_with_no_brief_prints_no_handoff_block_but_does_print_its_id(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    _, _, run = asyncio.run(_run_call(voxd_env, _script(tmp_path), _AGENT_ENDS_STEPS))
    report = run.result.stdout + run.result.stderr
    lines = _lines(report)
    assert lines[0].startswith("call: "), lines[0]
    assert not [x for x in lines if x.startswith(("handoff", "brief:"))], report
    assert "handoff" not in run.status
    assert "agent_end_call" in _trace_events(report)


def _place_then_read_handoff(
    env: dict[str, str], script: Path, brief: Path
) -> tuple[str, str]:
    """Place the briefed call, then read its handoff by the ID the call printed."""
    placed = _vox(
        env, "call", "--script", str(script), "--brief", str(brief), timeout=45
    )
    call_id = placed.stdout.splitlines()[0].removeprefix("call: ")
    read = _vox(env, "call", "handoff", "--call-id", call_id, timeout=45)
    refused = _vox(env, "call", "handoff", "--call-id", "0" * 32, timeout=45)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    return read.stdout, call_id


async def _verb_scenario(
    env: dict[str, str], script: Path, brief: Path
) -> tuple[str, str]:
    async with FakeConvAIAgent(_COMPLETE_STEPS) as agent:
        with FakeConvAIRest(agent.signed_url) as rest:
            env = {**env, "VOX_CONVAI_BASE_URL": rest.base_url}
            with _daemon(env):
                return await asyncio.to_thread(
                    _place_then_read_handoff, env, script, brief
                )


def test_the_handoff_verb_reads_the_sealed_handoff_of_the_call_by_its_id(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    out, _ = asyncio.run(
        _verb_scenario(voxd_env, _script(tmp_path), _brief_file(tmp_path))
    )
    assert out.splitlines()[0] == "handoff: complete", out
    assert "handoff answer fare Two dollars" in out

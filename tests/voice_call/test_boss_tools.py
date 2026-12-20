from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import pytest
from test_workers import FakeWorkerProvider, TrivialProfile, _fake_policy

from punt_vox.core.config import ConfigStore
from punt_vox.daemon.hook_exchanges import Exchange
from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.session_history import SessionHistory
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.policy import WorkerRepoPolicy
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.registry import WorkerRegistry
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

from .fakes import FakeSessions, FakeWorkers, payload, snapshot


def test_catalog_names_the_boss_research_note_and_history_tools() -> None:
    assert {tool.name for tool in BossTools.CATALOG} == {
        "start_worker",
        "steer_worker",
        "worker_status",
        "list_workers",
        "stop_worker",
        "remain_silent",
        "search_web",
        "read_docs",
        "note_handoff",
        "session_history",
    }


@pytest.mark.parametrize("name", ["steer_worker", "worker_status", "stop_worker"])
def test_worker_id_schema_accepts_spoken_opener_labels(name: str) -> None:
    tool = next(tool for tool in BossTools.CATALOG if tool.name == name)
    assert tool.parameters is not None
    properties = cast("dict[str, dict[str, str]]", tool.parameters["properties"])
    assert (
        "spoken worker label from this call's opener"
        in properties["worker_id"]["description"]
    )


async def test_identical_answers_to_two_decisions_both_reach_the_worker() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", pending_decision={"seq": 4}, prompt_epoch=4)]
    tools = _tools(workers)
    answer: dict[str, object] = {
        "worker_id": "abcd1234",
        "words": "Yes, allow it.",
        "choice": "approve",
        "prompt_seq": 4,
    }
    first = await tools.answer("steer_worker", answer)
    assert not first[1]
    assert await tools.answer("steer_worker", answer) == first
    workers.known = [payload("abcd1234", pending_decision={"seq": 9}, prompt_epoch=9)]
    answer["prompt_seq"] = 9
    assert not (await tools.answer("steer_worker", answer))[1]
    assert workers.steered == [
        ("abcd1234", "Yes, allow it.", False),
        ("abcd1234", "Yes, allow it.", False),
    ]
    assert workers.choices == ["approve", "approve"]


async def test_ordinary_steer_retry_with_the_same_tool_id_replays_the_receipt() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234")]
    tools = _tools(workers)
    arguments: dict[str, object] = {"worker_id": "abcd1234", "words": "Continue."}
    first = await tools.answer("steer_worker", arguments)
    assert not first[1]
    assert await tools.answer("steer_worker", arguments) == first
    assert workers.steered == [("abcd1234", "Continue.", False)]
    assert tools.replayed == 1


@pytest.mark.parametrize("choice", [None, "approve", "deny"])
async def test_reissued_steer_in_one_epoch_replays_even_after_pending_clears(
    choice: str | None,  # None exercises ordinary idle text instead of permission keys.
) -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", pending_decision={"seq": 4}, prompt_epoch=4)]
    tools = _tools(workers)
    arguments: dict[str, object] = {"worker_id": "abcd", "words": "Continue."}
    if choice is not None:
        arguments["choice"] = choice
        arguments["prompt_seq"] = 4
    first = await tools.answer("steer_worker", arguments)
    assert not first[1]
    workers.known = [payload("abcd1234", prompt_epoch=9 if choice is not None else 4)]
    reissued = {**arguments, "worker_id": "abcd1234", "urgent": False}
    if choice is not None:
        reissued["words"] = "CONTINUE!"
    assert await tools.answer("steer_worker", reissued) == first
    # A denial carries the fixed refusal, never the model's words.
    delivered = "No." if choice == "deny" else "Continue."
    assert workers.steered == [("abcd1234", delivered, False)]
    assert tools.replayed == 1


@pytest.mark.parametrize("epoch", [None, True, -1, "4"])
async def test_invalid_worker_prompt_epoch_cannot_deliver_a_steer(
    epoch: object,
) -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=epoch)]
    result, error = await _tools(workers).answer(
        "steer_worker",
        {"worker_id": "abcd1234", "words": "Continue."},
    )
    assert error and "worker prompt epoch" in result
    assert workers.steered == []


async def test_case_sensitive_instructions_in_one_epoch_both_reach_the_worker() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=4)]
    tools = _tools(workers)
    for words in ("Create README.md", "Create readme.md"):
        assert not (
            await tools.answer(
                "steer_worker", {"worker_id": "abcd1234", "words": words}
            )
        )[1]
    assert workers.steered == [
        ("abcd1234", "Create README.md", False),
        ("abcd1234", "Create readme.md", False),
    ]


async def test_identical_answers_to_two_idle_prompts_both_reach_the_worker() -> None:
    workers = FakeWorkers()
    workers.known = [
        payload(
            "abcd1234",
            pending_decision={"seq": 4, "notification_type": "idle_prompt"},
            prompt_epoch=4,
        )
    ]
    tools = _tools(workers)
    answer: dict[str, object] = {"worker_id": "abcd1234", "words": "Continue."}
    first = await tools.answer("steer_worker", answer)
    assert not first[1]
    assert await tools.answer("steer_worker", answer) == first
    workers.known = [
        payload(
            "abcd1234",
            pending_decision={"seq": 9, "notification_type": "idle_prompt"},
            prompt_epoch=9,
        )
    ]
    assert not (await tools.answer("steer_worker", answer))[1]
    assert workers.steered == [
        ("abcd1234", "Continue.", False),
        ("abcd1234", "Continue.", False),
    ]
    assert workers.choices == [None, None]


async def test_explicit_denial_and_receipt_reach_the_worker_boundary() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", pending_decision={"seq": 4})]
    result, error = await _tools(workers).answer(
        "steer_worker",
        {
            "worker_id": "abcd1234",
            "words": "No, don't run that",
            "choice": "deny",
            "prompt_seq": 4,
        },
    )
    assert not error
    assert json.loads(result)["choice"] == "deny"
    assert workers.choices == ["deny"]


async def test_invalid_choice_never_reaches_worker() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234")]
    result, error = await _tools(workers).answer(
        "steer_worker",
        {"worker_id": "abcd1234", "words": "maybe", "choice": "maybe"},
    )
    assert error and "choice must be approve or deny" in result
    assert workers.steered == []


async def test_status_advertises_choices_only_with_a_pending_decision() -> None:
    workers = FakeWorkers()
    workers.known = [
        payload(
            "abcd1234",
            pending_decision={"seq": 4, "notification_type": "permission_prompt"},
        )
    ]
    tools = _tools(workers)
    result, error = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    assert not error
    assert json.loads(result)["decision_choices"] == ["approve", "deny"]
    workers.known = [payload("abcd1234")]
    result, error = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    assert not error
    assert json.loads(result)["decision_choices"] == []
    workers.known = [
        payload(
            "abcd1234", pending_decision={"seq": 5, "notification_type": "idle_prompt"}
        )
    ]
    result, error = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    assert not error
    assert json.loads(result)["decision_choices"] == []


def _tools(workers: FakeWorkers) -> BossTools:
    return BossTools(workers, workers)


async def test_start_defaults_to_the_only_allowlisted_repo() -> None:
    workers = FakeWorkers()
    result, error = await _tools(workers).answer("start_worker", {"task": "fix x"})
    assert not error
    started = json.loads(result)
    assert (started["state"], started["lifecycle"]) == ("idle", "ready")
    assert workers.started == [("fix x", "/repo")]


async def test_start_without_project_needs_one_repo() -> None:
    tools = _tools(FakeWorkers(("/a", "/b")))
    result, error = await tools.answer("start_worker", {"task": "fix x"})
    assert error
    assert "/a" in json.loads(result)["error"]


@pytest.mark.parametrize(
    "arguments", [{"task": "fix x"}, {"task": "fix x", "project": "/repo"}]
)
async def test_start_with_an_empty_allowlist_names_the_fix(
    arguments: dict[str, object],
) -> None:
    """The dead end on 2026-11-23: four tries, 'allowlisted: []', no way out."""
    workers = FakeWorkers(())
    result, error = await _tools(workers).answer("start_worker", arguments)
    assert error
    message = json.loads(result)["error"]
    assert message == (
        "no repository is allowlisted for workers; "
        "run `vox worker allow <path>` on the daemon host"
    )
    assert workers.started == []


async def test_reask_during_a_slow_start_starts_one_worker() -> None:
    workers = FakeWorkers()
    workers.gate.clear()
    tools = _tools(workers)
    first = asyncio.create_task(tools.answer("start_worker", {"task": "fix x"}))
    await asyncio.sleep(0)
    first.cancel()  # barge-in: the agent abandons the pending call
    reask = asyncio.create_task(tools.answer("start_worker", {"task": "fix x"}))
    await asyncio.sleep(0)
    workers.gate.set()
    assert (await reask)[1] is False
    assert await tools.answer("start_worker", {"task": "fix x"}) == await reask
    assert workers.started == [("fix x", "/repo")]
    assert tools.replayed == 2


async def test_reask_spelling_out_defaults_replays_the_first_answer() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234")]
    tools = _tools(workers)
    first = await tools.answer("start_worker", {"task": "fix x"})
    spelled: dict[str, object] = {"task": "fix x", "project": "/repo"}
    assert await tools.answer("start_worker", spelled) == first
    steer: dict[str, object] = {"worker_id": "abcd", "words": "go"}
    await tools.answer("steer_worker", steer)
    await tools.answer("steer_worker", {**steer, "urgent": False})
    assert workers.started == [("fix x", "/repo")]
    assert workers.steered == [("abcd1234", "go", False)]


async def test_steer_resolves_a_spoken_prefix_and_passes_words_verbatim() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234"), payload("ef567890")]
    result, error = await _tools(workers).answer(
        "steer_worker",
        {"worker_id": "abcd", "words": "use tabs;", "urgent": True},
    )
    assert not error
    assert json.loads(result)["heard"] is True
    assert workers.steered == [("abcd1234", "use tabs;", True)]


async def test_steer_reconciles_the_roster_once() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=4)]
    with patch.object(workers, "workers", wraps=workers.workers) as listing:
        assert not (
            await _tools(workers).answer(
                "steer_worker", {"worker_id": "abcd", "words": "Continue."}
            )
        )[1]
        assert listing.await_count == 1
    assert workers.steered == [("abcd1234", "Continue.", False)]


async def test_ambiguous_or_short_ids_are_refused() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234"), payload("abcd9999")]
    tools = _tools(workers)
    for wanted in ("abcd", "a"):
        _, error = await tools.answer("stop_worker", {"worker_id": wanted})
        assert error
    assert workers.stopped == []


async def test_status_reports_curated_progress_only() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", goal="ship it", gaps={"x": 1})]
    result, _ = await _tools(workers).answer("worker_status", {"worker_id": "abcd1234"})
    assert json.loads(result)["progress"] == {"goal": "ship it"}


async def test_list_stop_and_silence() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234")]
    tools = _tools(workers)
    listed, _ = await tools.answer("list_workers", {})
    assert [w["worker_id"] for w in json.loads(listed)] == ["abcd1234"]
    stopped, _ = await tools.answer("stop_worker", {"worker_id": "abcd1234"})
    assert (json.loads(stopped)["state"], json.loads(stopped)["lifecycle"]) == (
        "finished",
        "stopped",
    )
    assert await tools.answer("remain_silent", {}) == (
        '{"silent": true}',
        False,
    )


async def test_unknown_tool_and_bad_arguments_are_errors() -> None:
    tools = _tools(FakeWorkers())
    assert (await tools.answer("rm_rf", {}))[1]
    assert (await tools.answer("start_worker", {"task": " "}))[1]
    assert (await tools.answer("steer_worker", {"worker_id": "x", "urgent": 1}))[1]


async def test_bad_repository_settings_fail_the_tool_not_the_call() -> None:
    class Unreadable(FakeWorkers):
        def repos(self) -> tuple[str, ...]:
            raise ValueError("worker_repos is not a list")

    workers = Unreadable()
    result, error = await _tools(workers).answer("start_worker", {"task": "fix x"})
    assert error
    assert "not a list" in json.loads(result)["error"]


async def test_start_refuses_a_project_that_is_not_a_path() -> None:
    result, error = await _tools(FakeWorkers()).answer(
        "start_worker", {"task": "fix x", "project": 3}
    )
    assert error
    assert "string" in json.loads(result)["error"]


def _unfenced(path: Path) -> OSError:
    """Return the fault Frontmatter raises for a file with no closing fence."""
    return OSError(errno.EBADMSG, "no closing ---", str(path))


def _policy(tmp_path: Path, content: bytes) -> tuple[Path, WorkerRepoPolicy]:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "vox.md").write_bytes(content)
    return config_dir / "vox.md", WorkerRepoPolicy(ConfigStore(config_dir))


def _assert_path_free_fault(
    answer: tuple[str, bool], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    result, error = answer
    assert error
    message = json.loads(result)["error"]
    for segment in tmp_path.parts[1:]:
        assert segment not in message, (segment, message)
    faults = [r for r in caplog.records if r.levelno == logging.ERROR]
    # The log keeps the path (its tail may be cut by the log field cap).
    assert any(tmp_path.parts[1] in r.getMessage() for r in faults), caplog.records


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads mode 000")
async def test_start_faults_without_the_path_on_an_unreadable_config(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path, policy = _policy(tmp_path, b'---\nworker_repos: "[]"\n---\n')
    path.chmod(0)
    tools = BossTools(FakeWorkers(), policy)
    try:
        with caplog.at_level(logging.ERROR):
            answer = await tools.answer("start_worker", {"task": "fix x"})
    finally:
        path.chmod(0o600)
    _assert_path_free_fault(answer, tmp_path, caplog)


async def test_start_faults_without_the_path_on_a_non_utf8_config(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _, policy = _policy(tmp_path, b'---\nworker_repos: "[]"\n\xff\n---\n')
    tools = BossTools(FakeWorkers(), policy)
    with caplog.at_level(logging.ERROR):
        result, error = await tools.answer("start_worker", {"task": "fix x"})
    assert error
    assert json.loads(result)["error"] == "operation failed"
    assert any(
        "utf-8" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR
    )


async def test_start_faults_without_the_path_on_a_malformed_config(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A config file the daemon cannot edit is its own fault, never the caller's."""
    path, policy = _policy(tmp_path, b'---\nworker_repos: "[]"\n---\n')
    tools = BossTools(FakeWorkers(), policy)
    with (
        patch.object(WorkerRepoPolicy, "repos", side_effect=_unfenced(path)),
        caplog.at_level(logging.ERROR),
    ):
        answer = await tools.answer("start_worker", {"task": "fix x"})
    _assert_path_free_fault(answer, tmp_path, caplog)


async def test_start_speaks_the_worktree_deadline_through_the_real_registry(
    tmp_path: Path,
) -> None:
    """A `git worktree add` past its deadline reaches the agent as a spoken error."""
    worktrees = MagicMock(spec=WorkerWorktrees)
    worktrees.create.side_effect = ValueError(
        "worker start timed out creating the worktree after 90 s"
    )
    registry = WorkerRegistry(
        _fake_policy(tmp_path, worktrees),
        WorkerRecords(tmp_path / "workers"),
        {"tmux": FakeWorkerProvider()},
        {"claude": TrivialProfile()},
    )
    answer = await BossTools(WorkerActor(registry), FakeWorkers()).answer(
        "start_worker", {"task": "fix x"}
    )
    assert answer == (
        '{"error": "worker start timed out creating the worktree after 90 s"}',
        True,
    )


async def test_status_says_what_the_worker_is_doing_now() -> None:
    workers = FakeWorkers()
    workers.known = [
        payload(
            "abcd1234",
            in_flight_tool="Bash",
            active_files=["/repo/a.py"],
            open_failure={"relay_seq": 2, "tool": "Edit", "result": "no match"},
            last_event_at=1000.0,
            worker_seq=3,
            prompt_epoch=0,
        )
    ]
    tools = BossTools(workers, workers, clock=lambda: 1042.0)
    result, error = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    assert not error
    status = json.loads(result)
    assert status["state"] == "working"
    assert status["lifecycle"] == "ready"
    assert status["activity"] == {
        "tool_in_flight": "Bash",
        "files": ["/repo/a.py"],
        "open_failure": {"tool": "Edit", "result": "no match"},
        "seconds_since_last_event": 42,
    }


async def test_every_tool_names_a_worker_by_spoken_state_and_lifecycle() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", worker_seq=3, prompt_epoch=0)]
    tools = BossTools(workers, workers, clock=lambda: 1.0)
    listed, _ = await tools.answer("list_workers", {})
    status, _ = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    for brief in (json.loads(listed)[0], json.loads(status)):
        assert (brief["state"], brief["lifecycle"]) == ("working", "ready")


async def test_the_open_failure_text_appears_once_in_a_status() -> None:
    workers = FakeWorkers()
    failure = {"relay_seq": 2, "tool": "Edit", "result": "no match for that text"}
    workers.known = [payload("abcd1234", open_failure=failure, worker_seq=3)]
    tools = BossTools(workers, workers, clock=lambda: 1.0)
    result, _ = await tools.answer("worker_status", {"worker_id": "abcd1234"})
    assert result.count("no match for that text") == 1
    assert json.loads(result)["activity"]["open_failure"]["result"] == (
        "no match for that text"
    )


def test_session_history_is_read_only_and_says_when_to_call_it() -> None:
    tool = next(t for t in BossTools.CATALOG if t.name == "session_history")
    assert "read-only" in tool.description
    assert "recent" in tool.description
    assert "search" in tool.description
    assert tool.parameters is not None
    properties = cast("dict[str, object]", tool.parameters["properties"])
    assert set(properties) == {"action", "query", "limit", "before"}
    assert tool.parameters["required"] == []


async def test_session_history_answers_from_the_calls_own_session() -> None:
    sessions = FakeSessions(a=snapshot()).said("a", Exchange("hello", "hi", sequence=1))
    tools = BossTools(
        FakeWorkers(),
        FakeWorkers(),
        caller=CallerTools(history=SessionHistory(sessions, "a")),
    )
    reply, is_error = await tools.answer("session_history", {})
    assert not is_error
    assert json.loads(reply)["exchanges"] == [
        {"position": 1, "user": "hello", "assistant": "hi"}
    ]


async def test_session_history_without_a_history_says_the_call_has_none() -> None:
    reply, is_error = await BossTools(FakeWorkers(), FakeWorkers()).answer(
        "session_history", {}
    )
    assert not is_error
    assert json.loads(reply)["exchanges"] == []


async def test_a_bad_session_history_request_is_refused_with_its_reason() -> None:
    sessions = FakeSessions(a=snapshot())
    tools = BossTools(
        FakeWorkers(),
        FakeWorkers(),
        caller=CallerTools(history=SessionHistory(sessions, "a")),
    )
    reply, is_error = await tools.answer("session_history", {"action": "delete"})
    assert is_error
    assert "action must be recent or search" in reply


def test_the_calls_status_never_keeps_what_the_agent_searched_for() -> None:
    assert not BossTools.keeps_arguments("session_history")

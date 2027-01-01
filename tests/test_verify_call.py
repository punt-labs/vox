"""The verify-call judge reads a call's report and names each failed expectation."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Protocol, cast

import pytest
from test_verify_actions import SpokenCall, rest, two_workers, which_one

from punt_vox.client.endpoint import RunFiles
from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.hook_exchanges import HookExchanges
from punt_vox.daemon.hook_exchanges.utterance import Utterance
from punt_vox.daemon.voice_call.session_block import SessionBlock

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.hook_snapshot import HookContextSnapshot

_TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, _TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


verify_workers = _load("verify_workers")  # verify_call imports it by name.
verify_judge = _load("verify_judge")  # verify_call imports it by name.
verify_script = _load("verify_script")
verify_actions = _load("verify_actions")
verify_call = _load("verify_call")
_CLEAN = verify_workers.Cleanup(started=("abcd1234",), left_running=(), problems=())

_GOOD = """\
call ended by caller | 2 tool calls | agent: Hi
agent: Hi, it's Vox. What are we working on?
user: What does the pallets flask repository say about application factories?
agent: One moment.
tool: read_docs({'repo': 'pallets/flask'}) -> ok
agent: Flask lets you build the app inside a function, which helps testing.
user: Search the web for the weather in Tokyo.
tool: search_web({}) -> ok
agent: It is sunny in Tokyo.
user: Please start a coding worker in this repository.
tool: start_worker({'task': 'git status'}) -> ok
agent: Started it.
user: Yes.
user: Tell me what the worker is doing right now.
tool: worker_status({'worker_id': 'abcd1234'}) -> ok
agent: It is running git status.
user: Please stop the git status worker you just started.
tool: stop_worker({'worker_id': 'abcd1234'}) -> ok
user: Yes.
user: Give me a minute, I need to think.
ended by caller
trace: /scratch/call.jsonl
"""


def _verdicts(
    report: str, *, search_key: bool = True, output: str = ""
) -> dict[str, str]:
    judged = verify_judge.Judge(
        report,
        output,
        search_key=search_key,
        launch_exit=0,
        trace=_TRACE,
        cleanup=_CLEAN,
    ).verdicts()
    return {v.name: v.status for v in judged}


def test_a_good_call_passes_every_expectation() -> None:
    assert set(_verdicts(_GOOD).values()) == {"PASS"}


def test_the_old_workers_opener_fails_the_greeting() -> None:
    old = _GOOD.replace(
        "Hi, it's Vox. What are we working on?",
        "Hello, this is Vox. I start, steer, check and stop coding workers in vox.",
    )
    assert _verdicts(old)["greeting"] == "FAIL"


def test_a_missing_or_failed_docs_call_fails() -> None:
    assert _verdicts(_GOOD.replace("read_docs", "other"))["docs"] == "FAIL"
    assert (
        _verdicts(
            _GOOD.replace(
                "read_docs({'repo': 'pallets/flask'}) -> ok", "read_docs({}) -> error"
            )
        )["docs"]
        == "FAIL"
    )


def test_markdown_in_an_agent_reply_fails_plain_words() -> None:
    marked = _GOOD.replace("Flask lets you", "## Answer Flask lets you")
    assert _verdicts(marked)["plain words"] == "FAIL"


def test_search_without_a_key_is_a_distinct_skip_never_a_pass() -> None:
    skipped = _verdicts(
        _GOOD.replace("tool: search_web({}) -> ok\n", ""), search_key=False
    )
    assert skipped["search"] == "SKIP"


def test_search_with_a_key_must_call_the_tool() -> None:
    assert (
        _verdicts(_GOOD.replace("tool: search_web({}) -> ok\n", ""))["search"] == "FAIL"
    )


@pytest.mark.parametrize(
    "nag", ["Are you there?", "Are you still there?", "still there"]
)
def test_a_nag_during_silence_fails(nag: str) -> None:
    nagged = _GOOD.replace("ended by caller", f"agent: {nag}\nended by caller")
    assert _verdicts(nagged)["silence"] == "FAIL"


def test_a_runtime_warning_on_hang_up_fails_a_clean_end() -> None:
    warned = _verdicts(_GOOD, output="RuntimeWarning: coroutine x was never awaited")
    assert warned["clean end"] == "FAIL"


def test_a_call_that_never_ended_fails_a_clean_end() -> None:
    assert _verdicts(_GOOD.replace("ended by caller\n", ""))["clean end"] == "FAIL"


_STATUS = (Path(__file__).parent / "fixtures" / "vox_call_status_ended.txt").read_text()


_WORKER_STATUS = (
    Path(__file__).parent / "fixtures" / "vox_call_status_worker.txt"
).read_text()


def test_the_real_status_text_with_worker_turns_passes_every_expectation() -> None:
    turns = _with_caller_turns(1, 2, 3, 4, 130, 190, 400, 450, 500)
    judged = verify_judge.Judge(
        _WORKER_STATUS,
        "",
        search_key=True,
        launch_exit=0,
        trace=turns,
        cleanup=_CLEAN,
    ).verdicts()
    assert {v.status for v in judged} == {"PASS"}


def test_a_real_status_text_without_worker_turns_fails_only_the_worker_ones() -> None:
    # The older capture predates the worker turns, so it holds no worker call.
    verdicts = _verdicts(_STATUS)
    assert verdicts.pop("worker status") == "FAIL"
    assert verdicts.pop("worker cleanup") == "FAIL"
    assert set(verdicts.values()) == {"PASS"}


def test_markdown_on_a_continuation_line_of_an_agent_reply_fails_plain_words() -> None:
    marked = _STATUS.replace("It covers tools", "## It covers tools")
    assert _verdicts(marked)["plain words"] == "FAIL"


def test_a_nag_on_a_continuation_line_fails_silence() -> None:
    nagged = _STATUS.replace("It covers tools", "Are you still there? It covers tools")
    assert _verdicts(nagged)["silence"] == "FAIL"


def test_the_first_agent_turn_is_judged_even_after_a_live_header_line() -> None:
    assert (
        verify_judge.Judge(_STATUS, "", search_key=True, launch_exit=0)
        .verdicts()[0]
        .status
        == "PASS"
    )


def test_the_script_starts_with_a_silent_lead_in_so_the_greeting_is_not_clipped() -> (
    None
):
    first = verify_script.script_plan(search=True)[0]
    assert first.text == ""
    assert first.pause_s >= 6


def test_the_docs_turn_is_unmistakable_to_speech_recognition() -> None:
    texts = [t.text for t in verify_script.script_plan(search=True)]
    assert (
        "What is the Python SDK repository for the Model Context Protocol? "
        "Look it up in the docs."
    ) in texts
    assert not any("flask" in t.lower() for t in texts)


def test_without_search_the_plan_leaves_out_the_search_turn() -> None:
    assert not any(
        "search the web" in t.text for t in verify_script.script_plan(search=False)
    )


_LIVE = (Path(__file__).parent / "fixtures" / "vox_call_status_live.txt").read_text()


def test_a_live_status_is_not_final() -> None:
    assert not verify_judge.is_final(_LIVE)


def test_an_ended_status_is_final() -> None:
    assert verify_judge.is_final(_STATUS)


def test_a_failed_status_is_final() -> None:
    assert verify_judge.is_final("call failed | 0 tool calls\nerror: boom\n")


@pytest.mark.parametrize("text", ["", "call idle", "call connecting | 0 tool calls"])
def test_empty_idle_or_connecting_status_is_not_final(text: str) -> None:
    assert not verify_judge.is_final(text)


def test_a_live_status_fails_the_clean_end_even_if_it_looks_complete() -> None:
    verdicts = {
        v.name: v
        for v in verify_judge.Judge(
            _LIVE, "", search_key=True, launch_exit=0
        ).verdicts()
    }
    assert verdicts["clean end"].status == "FAIL"
    assert "still live" in verdicts["clean end"].why


_TRACE: list[dict[str, object]] = [
    {"ms": 10, "dir": "recv", "type": "agent_response", "detail": {}},
    {
        "ms": 20,
        "dir": "recv",
        "type": "client_tool_call",
        "detail": {"tool_name": "read_docs"},
    },
    {
        "ms": 90,
        "dir": "recv",
        "type": "agent_tool_response",
        "detail": {"tool_name": "read_docs", "is_error": False},
    },
    {"ms": 120, "dir": "recv", "type": "agent_response", "detail": {}},
    {
        "ms": 200,
        "dir": "recv",
        "type": "agent_tool_response",
        "detail": {"tool_name": "worker_status", "is_error": False},
    },
    {
        "ms": 150,
        "dir": "note",
        "type": "worker_started",
        "detail": {"worker_id": "abcd1234"},
    },
    {
        "ms": 206,
        "dir": "note",
        "type": "worker_status_result",
        "detail": {
            "worker_id": "abcd1234",
            "state": "working",
            "lifecycle": "ready",
            "activity": {"files": [], "tool_in_flight": "Bash"},
        },
    },
    {"ms": 300, "dir": "recv", "type": "agent_response", "detail": {}},
]
_TRACE.extend(
    {"ms": ms, "dir": "recv", "type": "user_transcript", "detail": {}}
    for ms in (5, 60, 100, 130, 190, 400, 450, 500)
)


def _with_caller_turns(*times: float) -> list[dict[str, object]]:
    """Return the synthetic trace with its caller turns at exactly ``times``."""
    rows: list[dict[str, object]] = [
        dict(r) for r in _TRACE if r.get("type") != "user_transcript"
    ]
    rows.extend(
        {"ms": ms, "dir": "recv", "type": "user_transcript", "detail": {}}
        for ms in times
    )
    return rows


def _with_trace(trace: list[dict[str, object]] | None) -> dict[str, str]:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, launch_exit=0, trace=trace, cleanup=_CLEAN
    ).verdicts()
    return {v.name: v.status for v in judged}


def test_docs_passes_when_an_agent_reply_follows_the_tool_result() -> None:
    assert _with_trace(_TRACE)["docs"] == "PASS"


def test_docs_fails_when_the_agent_said_nothing_after_the_tool_result() -> None:
    assert _with_trace(_TRACE[:3])["docs"] == "FAIL"


def test_docs_fails_when_the_only_reply_came_before_the_tool_result() -> None:
    assert _with_trace([_TRACE[0], _TRACE[1], _TRACE[2]])["docs"] == "FAIL"


def test_docs_fails_when_there_is_no_trace_to_confirm_a_reply() -> None:
    assert _with_trace(None)["docs"] == "FAIL"


def test_docs_fails_when_the_tool_result_was_an_error() -> None:
    errored = [dict(row) for row in _TRACE]
    errored[2] = {**errored[2], "detail": {"tool_name": "read_docs", "is_error": True}}
    assert _with_trace(errored)["docs"] == "FAIL"


def test_a_quiet_agent_through_the_whole_silence_passes() -> None:
    quiet = _GOOD.replace(
        "user: Give me a minute, I need to think.\n",
        "user: Give me a minute, I need to think.\n",
    )
    assert _verdicts(quiet)["silence"] == "PASS"


def _which(tool: str) -> str:
    return f"/bin/{tool}"


@pytest.fixture(autouse=True)
def _named_voxd(monkeypatch: pytest.MonkeyPatch) -> None:
    """Name a voxd for the tool to call, and never wait: every command is faked."""
    monkeypatch.setenv("VOXD_PORT", "50001")
    monkeypatch.setattr(verify_call, "_SETTLE_WAIT_S", 0.0)


class _Recorder:
    """Stand in for subprocess.run: record every command, answer status as live."""

    def __init__(self, status: str) -> None:
        self.status = status
        self.commands: list[list[str]] = []

    def __call__(
        self, command: list[str], **_: object
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        out = self.status if command[-2:] == ["call", "status"] else ""
        return subprocess.CompletedProcess(command, 0, out, "")


def test_an_existing_live_call_is_refused_and_left_running(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recorder = _Recorder(_LIVE)
    monkeypatch.setattr(verify_call.subprocess, "run", recorder)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    assert verify_call.main() != 0
    assert "already live" in capsys.readouterr().out
    assert not any("stop" in command for command in recorder.commands)
    assert not any("--script" in command for command in recorder.commands)


def test_a_run_that_placed_no_call_never_stops_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder(_LIVE)
    monkeypatch.setattr(verify_call.subprocess, "run", recorder)
    verify_call.CallRun(tmp_path)._stop("")
    assert recorder.commands == []


def test_the_trace_named_by_the_status_text_is_read(tmp_path: Path) -> None:
    trace = tmp_path / "call.jsonl"
    trace.write_text('{"ms": 1, "type": "agent_response", "detail": {}}\n')
    loaded = verify_call.load_trace(f"call ended by caller\ntrace: {trace}\n")
    assert loaded is not None
    assert loaded.rows == [{"ms": 1, "type": "agent_response", "detail": {}}]
    assert loaded.dropped == 0
    assert verify_call.load_trace("call ended by caller\n") is None
    assert verify_call.load_trace(f"trace: {tmp_path / 'missing'}\n") is None


def _worker_status(
    report: str = _GOOD, trace: list[dict[str, object]] | None = _TRACE
) -> str:
    judged = verify_judge.Judge(
        report, "", search_key=True, launch_exit=0, trace=trace, cleanup=_CLEAN
    ).verdicts()
    return str(next(v.status for v in judged if v.name == "worker status"))


def _status_row(**detail: object) -> dict[str, object]:
    reading = {"worker_id": "abcd1234", **detail}
    return {"ms": 206, "dir": "note", "type": "worker_status_result", "detail": reading}


def _trace_with(row: dict[str, object]) -> list[dict[str, object]]:
    return [r for r in _TRACE if r.get("type") != "worker_status_result"] + [row]


def test_a_worker_started_and_read_with_a_valid_state_and_activity_passes() -> None:
    assert _worker_status() == "PASS"


def test_worker_status_fails_when_no_worker_was_started() -> None:
    report = _GOOD.replace("start_worker", "other")
    assert _worker_status(report) == "FAIL"


def test_worker_status_fails_when_the_agent_never_asked_the_worker() -> None:
    report = _GOOD.replace("tool: worker_status", "tool: other")
    assert _worker_status(report) == "FAIL"


def test_worker_status_fails_when_the_tool_errored() -> None:
    report = _GOOD.replace(
        "worker_status({'worker_id': 'abcd1234'}) -> ok", "worker_status({}) -> error"
    )
    assert _worker_status(report) == "FAIL"


def test_worker_status_fails_without_a_trace_to_read_the_result_from() -> None:
    assert _worker_status(trace=None) == "FAIL"


def test_worker_status_fails_when_the_trace_holds_no_result() -> None:
    bare = [r for r in _TRACE if r.get("type") != "worker_status_result"]
    assert _worker_status(trace=bare) == "FAIL"


@pytest.mark.parametrize("state", ["", "busy", "ready", None, 3])
def test_worker_status_fails_on_a_state_word_the_agent_may_not_speak(
    state: object,
) -> None:
    row = _status_row(state=state, lifecycle="ready", activity={"files": []})
    assert _worker_status(trace=_trace_with(row)) == "FAIL"


@pytest.mark.parametrize("state", ["working", "blocked", "idle", "finished"])
def test_worker_status_passes_every_spoken_state_word(state: str) -> None:
    row = _status_row(state=state, lifecycle="ready", activity={"files": []})
    assert _worker_status(trace=_trace_with(row)) == "PASS"


@pytest.mark.parametrize("activity", [None, "busy", [], 3])
def test_worker_status_fails_when_activity_is_not_an_object(activity: object) -> None:
    row = _status_row(state="working", lifecycle="ready", activity=activity)
    assert _worker_status(trace=_trace_with(row)) == "FAIL"


def test_worker_status_fails_without_a_lifecycle() -> None:
    row = _status_row(state="working", lifecycle="", activity={})
    assert _worker_status(trace=_trace_with(row)) == "FAIL"


def test_worker_status_fails_when_no_reply_follows_the_result() -> None:
    cut = [r for r in _TRACE if r["ms"] != 300]
    assert _worker_status(trace=cut) == "FAIL"


def test_worker_status_fails_for_a_worker_this_call_never_started() -> None:
    row = _status_row(
        worker_id="old-worker", state="working", lifecycle="ready", activity={}
    )
    assert _worker_status(trace=_trace_with(row)) == "FAIL"


def test_worker_status_fails_when_the_trace_shows_no_worker_started() -> None:
    bare = [r for r in _TRACE if r.get("type") != "worker_started"]
    assert _worker_status(trace=bare) == "FAIL"


def test_the_plan_starts_the_worker_before_asking_what_it_is_doing() -> None:
    texts = [t.text for t in verify_script.script_plan(search=False)]
    start = next(i for i, t in enumerate(texts) if "start a coding worker" in t)
    status = next(i for i, t in enumerate(texts) if "what the worker is doing" in t)
    assert start + 1 == status


def test_the_start_pauses_long_enough_for_the_worker_to_launch() -> None:
    plan = verify_script.script_plan(search=False)
    start = next(i for i, t in enumerate(plan) if "start a coding worker" in t.text)
    assert plan[start].pause_s >= 45


def test_the_stop_request_names_the_worker_it_started() -> None:
    texts = [t.text for t in verify_script.script_plan(search=False)]
    stop = next(i for i, t in enumerate(texts) if "stop" in t and "worker" in t)
    assert "git status worker you just started" in texts[stop]


def test_the_plan_has_no_bare_yes_turn() -> None:
    texts = [t.text for t in verify_script.script_plan(search=False)]
    assert "Yes." not in texts


def test_the_worker_task_is_read_only() -> None:
    texts = " ".join(t.text for t in verify_script.script_plan(search=False))
    assert "must not change any file" in texts


def _stub_script(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Replace the audio-generating script step with an empty script path."""

    def script(self: object, *, search: bool) -> Path:
        return directory / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_script", script)


def _stub_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every status text read as the synthetic trace."""

    def load(status: str) -> object:
        return verify_call.Trace(_TRACE, 0)

    monkeypatch.setattr(verify_call, "load_trace", load)


def _cleanup_verdict(cleanup: object, report: str = _GOOD) -> tuple[str, str]:
    judged = verify_judge.Judge(
        report, "", search_key=True, launch_exit=0, trace=_TRACE, cleanup=cleanup
    ).verdicts()
    verdict = next(v for v in judged if v.name == "worker cleanup")
    return str(verdict.status), str(verdict.why)


def test_a_started_worker_the_agent_stopped_passes_worker_cleanup() -> None:
    assert _cleanup_verdict(_CLEAN)[0] == "PASS"


def test_worker_cleanup_fails_without_a_cleanup_report() -> None:
    assert _cleanup_verdict(None)[0] == "FAIL"


def test_a_worker_the_agent_left_running_fails_worker_cleanup() -> None:
    left = verify_workers.Cleanup(("abcd1234",), ("abcd1234",), ())
    status, why = _cleanup_verdict(left)
    assert status == "FAIL"
    assert "abcd1234" in why


def test_a_cleanup_problem_fails_worker_cleanup_and_is_shown() -> None:
    broken = verify_workers.Cleanup(("abcd1234",), (), ("vox worker list failed: x",))
    status, why = _cleanup_verdict(broken)
    assert status == "FAIL"
    assert "vox worker list failed: x" in why


def test_worker_cleanup_fails_when_stop_worker_never_succeeded() -> None:
    report = _GOOD.replace("stop_worker({'worker_id': 'abcd1234'}) -> ok", "x() -> ok")
    assert _cleanup_verdict(_CLEAN, report)[0] == "FAIL"


def test_worker_cleanup_fails_when_the_call_started_no_worker() -> None:
    assert _cleanup_verdict(verify_workers.Cleanup((), (), ()))[0] == "FAIL"


def _report(trace: Path | None) -> str:
    """Return a good end-of-call report whose trace line names ``trace``."""
    line = f"trace: {trace}\n" if trace else ""
    return _GOOD.replace("trace: /scratch/call.jsonl\n", line)


_CALL, _OTHER_CALL = "c" * 32, "d" * 32  # This run's call and another session's.


class _Voxd:
    """Stand in for subprocess.run around one placed call and its workers."""

    def __init__(
        self, trace: Path | None, before: dict[str, str], after: dict[str, str]
    ) -> None:
        self.trace = trace
        self.before = before
        self.after = after
        self.starts: dict[str, str] = {}  # The workers every launch adds to after.
        self.stop_worker_code = 0
        self.retire_code = 0
        self.launched = False
        self.launch_code = 0
        self.printed_id = f"call: {_CALL}\n"  # The first line a launch prints.
        self.launch_out: str | None = None  # None: the report of ``trace``.
        self.status_out: str | None = None  # None: the report of ``trace``.
        self.before_code = 0
        self.after_code = 0
        self.pre_status = "call idle\n"  # What status says before the launch.
        self.post_statuses: list[str] = []  # Answers after the launch, in order.
        self.status_reads = 0
        self.status_fails: set[int] = set()  # 1-based status reads that exit 1.
        self.stop_call_code = 0
        self.launch_raises: BaseException | None = None
        self.commands: list[list[str]] = []
        self.launch_options: list[dict[str, object]] = []

    def __call__(
        self, command: list[str], **options: object
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if "--script" in command:
            self.launch_options.append(options)
        if command[-2:] == ["call", "status"]:
            self.status_reads += 1
            if self.status_reads in self.status_fails:
                return subprocess.CompletedProcess(command, 1, "", "no voxd")
            out = _report(self.trace) if self.status_out is None else self.status_out
            if self.launched and self.post_statuses:
                out = (
                    self.post_statuses.pop(0)
                    if len(self.post_statuses) > 1
                    else self.post_statuses[0]
                )
            out = out if self.launched else self.pre_status
            return subprocess.CompletedProcess(command, 0, out, "")
        if command[-2:] == ["call", "stop"]:
            return subprocess.CompletedProcess(
                command, self.stop_call_code, "", "stop broke"
            )
        if "--script" in command:
            self.launched = True
            self.after |= self.starts
            if self.launch_raises is not None:
                raise self.launch_raises
            out = _report(self.trace) if self.launch_out is None else self.launch_out
            out = self.printed_id + out
            err = "Call unavailable" if self.launch_code else ""
            return subprocess.CompletedProcess(command, self.launch_code, out, err)
        if command[3:4] == ["worker"]:
            return self._worker(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def _worker(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        code, out = 0, ""
        match command[4:]:
            case ["list"]:
                code = self.after_code if self.launched else self.before_code
                workers = self.after if self.launched else self.before
                rows = [
                    {"id": i, "state": s, "task": f"task of {i}"}
                    for i, s in workers.items()
                ]
                out = json.dumps(rows) if code == 0 else ""
            case ["stop", worker]:
                if (code := self.stop_worker_code) == 0:
                    self.after[worker] = "stopped"
            case ["retire", worker, "--force"]:
                if (code := self.retire_code) == 0:
                    del self.after[worker]
            case other:
                raise AssertionError(f"unexpected worker command: {other}")
        return subprocess.CompletedProcess(command, code, out, "no voxd")

    def discards(self) -> list[str]:
        return [c[5] for c in self.commands if c[3:5] == ["worker", "retire"]]

    def stops(self) -> list[str]:
        return [c[-1] for c in self.commands if c[3:5] == ["worker", "stop"]]

    def call_stops(self) -> list[list[str]]:
        return [c for c in self.commands if c[-2:] == ["call", "stop"]]

    def scripts(self) -> list[list[str]]:
        return [c for c in self.commands if "--script" in c]


def _trace_file(directory: Path, *worker_ids: str, call_id: str = _CALL) -> Path:
    path = directory / f"call-{call_id}.jsonl"
    rows = [
        {"ms": 1, "dir": "note", "type": "worker_started", "detail": {"worker_id": i}}
        for i in worker_ids
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


class _Row(Protocol):
    """The fields of a WorkerRow these tests read."""

    @property
    def id(self) -> str: ...


class _Cleanup(Protocol):
    """The fields of a Cleanup these tests read."""

    @property
    def started(self) -> tuple[str, ...]: ...

    @property
    def left_running(self) -> tuple[str, ...]: ...

    @property
    def problems(self) -> tuple[str, ...]: ...

    @property
    def unproven(self) -> tuple[_Row, ...]: ...


def _place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, voxd: _Voxd
) -> tuple[_Cleanup, str]:
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    _stub_script(monkeypatch, tmp_path)
    run = verify_call.CallRun(tmp_path)
    status, _ = run.place(search=False)
    cleanup: _Cleanup = run.cleanup
    return cleanup, str(status)


def test_the_placed_call_never_inherits_the_callers_session_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "the-session-running-this-tool")
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    _place(tmp_path, monkeypatch, voxd)
    (options,) = voxd.launch_options
    env = cast("dict[str, str]", options["env"])
    assert "CLAUDE_CODE_SESSION_ID" not in env
    assert env["PATH"] == os.environ["PATH"]


def test_a_call_stops_only_the_workers_its_trace_says_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(
        _trace_file(tmp_path, "new"), {"old": "ready"}, {"old": "ready", "new": "ready"}
    )
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == ["new"]
    assert cleanup.left_running == ("new",)
    assert cleanup.unproven == ()


def test_a_worker_started_without_a_trace_note_is_named_and_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {"w1": "ready"})
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == []
    assert [r.id for r in cleanup.unproven] == ["w1"]


def test_a_call_cancelled_mid_launch_reports_the_start_and_names_new_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(None, {}, {"w2": "starting"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert status == ""
    assert voxd.stops() == []
    assert "could not be found" in cleanup.problems[0]
    assert [r.id for r in cleanup.unproven] == ["w2"]


def test_another_sessions_worker_started_in_the_window_is_named_not_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "ready", "other": "ready"})
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == ["new"]
    assert [r.id for r in cleanup.unproven] == ["other"]
    assert voxd.after["other"] == "ready"


def test_a_refused_launch_never_sweeps_the_previous_calls_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = tmp_path / "older"
    older.mkdir()
    voxd = _Voxd(None, {"old-worker": "ready"}, {"old-worker": "ready"})
    voxd.launch_code = 1
    voxd.launch_out = ""
    voxd.pre_status = _report(_trace_file(older, "old-worker", call_id=_OTHER_CALL))
    voxd.status_out = voxd.pre_status
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == []
    assert status == ""
    assert "exited 1 without a report" in cleanup.problems[0]
    assert "Call unavailable" in cleanup.problems[0]


def test_a_status_that_belongs_to_another_call_is_not_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    mine = _trace_file(tmp_path, "new")
    voxd = _Voxd(mine, {}, {"new": "stopped"})
    voxd.status_out = _report(_trace_file(other, "someone-elses", call_id=_OTHER_CALL))
    # A real launch prints its progress lines, then the end-of-call report.
    voxd.launch_out = (
        "call connecting | 0 tool calls\n"
        "call live | 1 tool calls | user: hello\n" + _report(mine)
    )
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert status.startswith("call ended")
    assert verify_judge.is_final(status)
    assert "call live" not in status
    assert str(mine) in status
    assert "someone-elses" not in status
    assert cleanup.started == ("new",)


def test_the_workers_are_listed_before_the_call_is_placed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.before_code = 1
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    _stub_script(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="no voxd"):
        verify_call.CallRun(tmp_path).place(search=False)
    assert voxd.scripts() == []


def _run_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, voxd: _Voxd, *, search: bool
) -> int:
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: search)
    _stub_script(monkeypatch, tmp_path)
    _stub_trace(monkeypatch)
    return int(verify_call.main())


def test_a_worker_list_failing_after_the_call_does_not_hide_the_verdicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "abcd1234"), {}, {})
    voxd.after_code = 1
    assert _run_main(monkeypatch, tmp_path, voxd, search=False) == 1
    out = capsys.readouterr().out
    assert "PASS greeting" in out
    assert "FAIL worker cleanup" in out
    assert "no voxd" in out


def test_a_clean_run_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "abcd1234"), {}, {"abcd1234": "stopped"})
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 0
    assert "PASS worker cleanup" in capsys.readouterr().out


def test_a_leftover_worker_makes_the_run_exit_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "abcd1234"), {}, {"abcd1234": "ready"})
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    assert "left" in capsys.readouterr().out


def test_an_unproven_worker_fails_the_run_and_names_how_to_stop_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(
        _trace_file(tmp_path, "abcd1234"),
        {},
        {"abcd1234": "stopped", "w9": "ready"},
    )
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    out = capsys.readouterr().out
    assert "FAIL worker cleanup" in out
    assert "vox worker stop w9" in out
    assert voxd.stops() == []


def test_a_workers_list_that_fails_before_the_call_stops_the_run_unplaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.before_code = 1
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 4
    assert "FAIL setup" in capsys.readouterr().out
    assert voxd.scripts() == []


def test_a_reply_after_the_next_caller_turn_is_not_the_spoken_status() -> None:
    late = [r for r in _TRACE if r["ms"] != 300]
    late.append({"ms": 450, "dir": "recv", "type": "agent_response", "detail": {}})
    assert _worker_status(trace=late) == "FAIL"


def test_a_reply_when_no_caller_turn_follows_is_the_spoken_status() -> None:
    report = _GOOD[: _GOOD.index("user: Please stop")] + "ended by caller\n"
    trace = _with_caller_turns(5, 60, 100, 130, 190)
    trace.append({"ms": 450, "dir": "recv", "type": "agent_response", "detail": {}})
    judged = verify_judge.Judge(
        report, "", search_key=True, launch_exit=0, trace=trace, cleanup=_CLEAN
    ).verdicts()
    assert next(v for v in judged if v.name == "worker status").status == "PASS"


@pytest.mark.parametrize(
    "activity",
    [{}, {"tool_in_flight": "Bash"}, {"files": "a.py"}, {"files": [1]}],
)
def test_worker_status_fails_when_activity_has_no_files_list(
    activity: dict[str, object],
) -> None:
    row = _status_row(state="working", lifecycle="ready", activity=activity)
    assert _worker_status(trace=_trace_with(row)) == "FAIL"


def test_an_unproven_worker_fails_worker_cleanup_and_is_named() -> None:
    row = verify_workers.WorkerRow("w9", "ready", "do things")
    status, why = _cleanup_verdict(
        verify_workers.Cleanup(("abcd1234",), (), (), (row,))
    )
    assert status == "FAIL"
    assert "w9" in why
    assert "vox worker stop w9" in why


def _live(trace: Path) -> str:
    return _report(trace).replace("call ended by caller", "call live", 1)


def test_a_finished_launch_has_nothing_left_to_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})
    other = tmp_path / "foreign"
    other.mkdir()
    voxd.status_out = _live(_trace_file(other, "x", call_id=_OTHER_CALL))
    _place(tmp_path, monkeypatch, voxd)
    assert voxd.call_stops() == []


def test_a_live_call_with_a_foreign_trace_is_never_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "foreign"
    other.mkdir()
    foreign = _trace_file(other, "x", call_id=_OTHER_CALL)
    voxd = _Voxd(None, {}, {})
    voxd.pre_status = _report(foreign)
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.status_out = _live(foreign)
    _place(tmp_path, monkeypatch, voxd)
    assert voxd.call_stops() == []


def test_a_timed_out_launch_still_stops_its_own_live_call_and_its_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = _trace_file(tmp_path, "new")
    voxd = _Voxd(mine, {}, {"new": "ready"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(mine), _live(mine), _report(mine)]
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert len(voxd.call_stops()) == 1
    assert voxd.stops() == ["new"]
    assert cleanup.started == ("new",)
    assert cleanup.problems == ()
    assert str(mine) in status


def test_a_timed_out_launch_whose_call_already_ended_recovers_its_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = _trace_file(tmp_path, "new")
    voxd = _Voxd(mine, {}, {"new": "exited"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert voxd.call_stops() == []
    assert str(mine) in status
    assert cleanup.started == ("new",)
    assert cleanup.unproven == ()


def test_the_launch_timeout_is_the_generated_audio_plus_pauses_plus_a_drain() -> None:
    # Measured speech of the generated turns: 27.4 s without search, 31.5 s with.
    for search, speech in ((False, 27.4), (True, 31.5)):
        plan = verify_script.script_plan(search=search)
        total = sum(turn.pause_s for turn in plan)
        timeout = verify_script.launch_timeout_s(search=search, audio_s=speech + 6)
        assert total + 30 <= timeout <= total + 90


def test_the_timeout_grows_with_the_audio_that_was_generated() -> None:
    short = verify_script.launch_timeout_s(search=True, audio_s=10)
    assert verify_script.launch_timeout_s(search=True, audio_s=40) >= short + 30


def test_the_script_records_how_long_its_generated_audio_plays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pcm(self: object, index: int, text: str, pause_s: int) -> Path:
        path = tmp_path / f"t{index}.pcm"
        path.write_bytes(bytes(64000))  # 2 s of 16 kHz mono s16le.
        return path

    monkeypatch.setattr(verify_call.CallRun, "_pcm", pcm)
    run = verify_call.CallRun(tmp_path)
    run._script(search=False)
    assert run.audio_s == 2.0 * len(verify_script.script_plan(search=False))


def test_a_scripted_call_that_runs_to_the_timeout_is_a_clean_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = _trace_file(tmp_path, "abcd1234")
    voxd = _Voxd(trace, {}, {"abcd1234": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(trace), _live(trace), _report(trace)]
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 0
    out = capsys.readouterr().out
    assert "PASS clean end" in out
    assert "PASS worker cleanup" in out


def test_a_call_that_never_ends_after_the_timeout_still_fails_clean_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = _trace_file(tmp_path, "abcd1234")
    voxd = _Voxd(trace, {}, {"abcd1234": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(trace)]
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    assert "FAIL clean end" in capsys.readouterr().out


@pytest.mark.parametrize("code", [1, 2, 130])
def test_any_other_non_zero_launch_exit_still_fails_clean_end(code: int) -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, launch_exit=code, trace=_TRACE, cleanup=_CLEAN
    ).verdicts()
    assert next(v for v in judged if v.name == "clean end").status == "FAIL"


def test_the_timeout_exit_of_a_scripted_launch_is_an_expected_end() -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, launch_exit=124, trace=_TRACE, cleanup=_CLEAN
    ).verdicts()
    assert next(v for v in judged if v.name == "clean end").status == "PASS"


def test_the_launch_runs_under_that_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})
    _place(tmp_path, monkeypatch, voxd)
    command = voxd.scripts()[0]
    assert command[:2] == [
        "timeout",
        str(verify_script.launch_timeout_s(search=False, audio_s=0.0)),
    ]


def test_a_failed_call_stop_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = _trace_file(tmp_path)
    voxd = _Voxd(mine, {}, {})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.stop_call_code = 1
    voxd.status_out = _live(mine)
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert any("vox call stop" in p and "stop broke" in p for p in cleanup.problems)


def test_a_status_trace_equal_to_the_pre_launch_one_is_not_this_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = _trace_file(tmp_path, "old-worker", call_id=_OTHER_CALL)
    voxd = _Voxd(None, {"old-worker": "ready"}, {"old-worker": "ready"})
    voxd.pre_status = _report(older)
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.status_out = _report(older)
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == []
    assert voxd.call_stops() == []
    assert status == ""
    assert cleanup.started == ()


def test_a_launch_that_never_returns_still_reports_the_cleanup_and_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(None, {}, {"w7": "ready"})
    voxd.launch_raises = subprocess.TimeoutExpired(["vox"], 435)
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    out = capsys.readouterr().out
    assert "FAIL worker cleanup" in out
    assert "TimeoutExpired" in out
    assert "w7" in out
    assert voxd.stops() == []


def test_a_script_that_cannot_be_built_is_a_failed_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(None, {}, {})

    def broken(self: object, *, search: bool) -> Path:
        raise subprocess.CalledProcessError(1, ["say"])

    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: True)
    monkeypatch.setattr(verify_call.CallRun, "_script", broken)
    assert verify_call.main() == 4
    assert "FAIL setup: the call could not be run (Called" in capsys.readouterr().out
    assert voxd.scripts() == []


def test_a_non_zero_launch_exit_fails_the_run_even_with_a_good_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "abcd1234"), {}, {"abcd1234": "stopped"})
    voxd.launch_code = 1
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    assert "FAIL clean end" in capsys.readouterr().out


def test_a_zero_launch_exit_is_a_clean_end() -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, trace=_TRACE, cleanup=_CLEAN, launch_exit=0
    ).verdicts()
    assert {v.status for v in judged} == {"PASS"}


def test_a_launch_exit_other_than_zero_fails_the_clean_end() -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, trace=_TRACE, cleanup=_CLEAN, launch_exit=1
    ).verdicts()
    verdict = next(v for v in judged if v.name == "clean end")
    assert verdict.status == "FAIL"
    assert "exit 1" in verdict.why


def test_every_problem_and_the_left_running_worker_share_one_message() -> None:
    both = verify_workers.Cleanup(
        ("abcd1234",), ("abcd1234",), ("vox call stop failed: x",)
    )
    status, why = _cleanup_verdict(both)
    assert status == "FAIL"
    assert "vox call stop failed: x" in why
    assert "left abcd1234 running" in why


def test_a_new_worker_that_already_ended_is_information_not_a_failure() -> None:
    ended = verify_workers.WorkerRow("w9", "exited", "do things")
    cleanup = verify_workers.Cleanup(("abcd1234",), (), (), (), (ended,))
    status, why = _cleanup_verdict(cleanup)
    assert status == "PASS"
    assert "w9" in why
    assert "already ended" in why


def _hung_beside_another_call(tmp_path: Path) -> _Voxd:
    """Return a voxd whose launch is killed while another session's call is live."""
    theirs = tmp_path / "theirs"
    theirs.mkdir()
    voxd = _Voxd(None, {}, {})
    voxd.starts = {"w1": "ready", "w2": "ready"}
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.status_out = _live(_trace_file(theirs, "w1", "w2", call_id=_OTHER_CALL))
    return voxd


def test_a_hung_launch_never_touches_the_call_and_workers_of_another_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _hung_beside_another_call(tmp_path)
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert (voxd.call_stops(), voxd.stops()) == ([], [])
    assert (status, cleanup.started) == ("", ())
    assert any(f"call {_CALL} could not be found" in p for p in cleanup.problems)


@pytest.mark.parametrize("printed", ["", "call: \n", "call: d\n"])
def test_a_launch_that_printed_no_call_id_adopts_nothing_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, printed: str
) -> None:
    voxd = _hung_beside_another_call(tmp_path)
    voxd.printed_id = printed
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert (voxd.call_stops(), voxd.stops()) == ([], [])
    assert cleanup.started == ()
    assert any("printed no call id" in p for p in cleanup.problems)


def test_a_launch_that_never_returned_is_found_by_the_id_it_had_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "ready"})
    voxd.launch_raises = subprocess.TimeoutExpired(
        ["vox"], 435, output=f"call: {_CALL}\n".encode()
    )
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert voxd.stops() == ["new"]
    assert cleanup.started == ("new",)


def _refused_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, code: int, live_trace: Path
) -> tuple[_Voxd, _Cleanup, str]:
    previous = _trace_file(tmp_path, "mine-previous", call_id=_OTHER_CALL)
    voxd = _Voxd(None, {"theirs": "ready"}, {"theirs": "ready"})
    voxd.pre_status = _report(previous)
    voxd.launch_code = code
    voxd.launch_out = ""
    voxd.status_out = _live(live_trace)
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    return voxd, cleanup, status


def test_a_launch_that_exits_one_without_a_report_adopts_no_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    voxd, cleanup, status = _refused_launch(
        tmp_path,
        monkeypatch,
        code=1,
        live_trace=_trace_file(other, "theirs", call_id=_OTHER_CALL),
    )
    assert voxd.call_stops() == []
    assert voxd.stops() == []
    assert status == ""
    assert cleanup.started == ()
    assert any("exited 1 without a report" in p for p in cleanup.problems)
    assert all("could not be found" not in p for p in cleanup.problems)


def test_a_killed_launch_still_adopts_the_call_that_appeared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = tmp_path / "mine"
    mine.mkdir()
    trace = _trace_file(mine, "new")
    voxd = _Voxd(trace, {}, {"new": "ready"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(trace), _live(trace), _report(trace)]
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert len(voxd.call_stops()) == 1
    assert voxd.stops() == ["new"]
    assert cleanup.problems == ()


def test_a_call_that_ended_before_the_stop_is_not_a_failed_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _trace_file(tmp_path, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.stop_call_code = 2
    voxd.post_statuses = [_live(trace), _live(trace), _report(trace)]
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert len(voxd.call_stops()) == 1
    assert all("vox call stop" not in p for p in cleanup.problems)


def test_a_call_that_already_ended_is_not_stopped_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _trace_file(tmp_path, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_report(trace)]
    _place(tmp_path, monkeypatch, voxd)
    assert voxd.call_stops() == []


def test_a_status_taken_over_by_another_call_is_said_plainly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = tmp_path / "mine"
    mine.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    trace = _trace_file(mine, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [
        _live(trace),
        _live(trace),
        _report(_trace_file(other, call_id=_OTHER_CALL)),
    ]
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert any("another call replaced the status" in p for p in cleanup.problems)
    assert all("never ended" not in p for p in cleanup.problems)


def test_trace_rows_that_are_not_objects_are_counted_not_hidden(tmp_path: Path) -> None:
    path = tmp_path / "call.jsonl"
    path.write_text(
        '[1]\n"x"\n3\n{"type": "worker_started", "detail": {"worker_id": "w"}}\n'
    )
    loaded = verify_call.load_trace(f"trace: {path}")
    assert loaded is not None
    assert loaded.rows == [{"type": "worker_started", "detail": {"worker_id": "w"}}]
    assert loaded.dropped == 3


def test_a_failure_after_the_call_was_placed_is_not_called_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})

    def broken(
        self: object, launch: object, printed: str
    ) -> tuple[str, str, list[str]]:
        raise ValueError("boom")

    monkeypatch.setattr(verify_call.CallRun, "_attribute", broken)
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 1
    out = capsys.readouterr().out
    assert "boom" in out
    assert "FAIL setup" not in out


def test_a_launch_that_never_returned_is_judged_as_such() -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, launch_exit=None, trace=_TRACE, cleanup=_CLEAN
    ).verdicts()
    verdict = next(v for v in judged if v.name == "clean end")
    assert verdict.status == "FAIL"
    assert "did not return" in verdict.why
    assert "-1" not in verdict.why


def test_a_judge_cannot_be_built_without_a_launch_exit() -> None:
    with pytest.raises(TypeError, match="launch_exit"):
        verify_judge.Judge(_GOOD, "", search_key=True)


def test_a_status_read_that_fails_while_hanging_up_says_to_run_vox_call_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _trace_file(tmp_path, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(trace), _live(trace)]
    voxd.status_fails = {2}  # The read inside the hang-up.
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    joined = "; ".join(cleanup.problems)
    assert voxd.call_stops() == []
    assert "could not read the call status to hang up; run `vox call stop`" in joined
    assert "no voxd" in joined
    assert "never ended after the hang-up" not in joined


def test_a_call_still_live_after_the_hang_up_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _trace_file(tmp_path, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.post_statuses = [_live(trace)]
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    joined = "; ".join(cleanup.problems)
    assert "the call is still live; run `vox call stop`" in joined
    assert "never ended after the hang-up" not in joined


def test_a_failed_status_read_after_the_launch_is_reported_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _trace_file(tmp_path, "new")
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    voxd.launch_code = 124
    voxd.launch_out = ""
    voxd.status_fails = {1}  # The read that recovers the report.
    cleanup, status = _place(tmp_path, monkeypatch, voxd)
    assert status == ""
    assert any("could not read the call status" in p for p in cleanup.problems)


def test_a_failed_status_read_is_not_taken_for_no_live_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.status_fails = {1}  # main's check for an already-live call.
    assert _run_main(monkeypatch, tmp_path, voxd, search=True) == 3
    assert "FAIL setup: could not read the call status" in capsys.readouterr().out
    assert voxd.scripts() == []


def test_dropped_trace_rows_fail_the_cleanup_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = tmp_path / f"call-{_CALL}.jsonl"
    trace.write_text(
        '[1]\n{"type": "worker_started", "detail": {"worker_id": "new"}}\n'
    )
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    cleanup, _ = _place(tmp_path, monkeypatch, voxd)
    assert any("1 row" in p and "not objects" in p for p in cleanup.problems)


def test_a_half_written_trace_fails_the_run_but_the_other_verdicts_are_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / f"call-{_CALL}.jsonl"
    trace.write_text(
        '{"type": "worker_started", "detail": {"worker_id": "new"}}\n{"ms": 1, "ty'
    )
    voxd = _Voxd(trace, {}, {"new": "stopped"})
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: True)
    _stub_script(monkeypatch, tmp_path)
    assert verify_call.main() == 1
    out = capsys.readouterr().out
    assert "FAIL run: trace unreadable" in out
    assert "PASS greeting" in out


def test_a_launch_killed_by_sighup_is_reported_as_exit_minus_one() -> None:
    judged = verify_judge.Judge(
        _GOOD, "", search_key=True, launch_exit=-1, trace=_TRACE, cleanup=_CLEAN
    ).verdicts()
    verdict = next(v for v in judged if v.name == "clean end")
    assert verdict.status == "FAIL"
    assert "exit -1" in verdict.why
    assert "did not return" not in verdict.why


def test_a_preliminary_unanswered_lookup_does_not_hide_a_complete_status_exchange() -> (
    None
):
    early: list[dict[str, object]] = [
        {
            "ms": 125,
            "dir": "recv",
            "type": "agent_tool_response",
            "detail": {"tool_name": "worker_status", "is_error": False},
        },
    ]
    assert _worker_status(trace=[*_TRACE, *early]) == "PASS"


def test_a_status_the_agent_never_answers_before_the_next_turn_still_fails() -> None:
    early: list[dict[str, object]] = [
        {
            "ms": 125,
            "dir": "recv",
            "type": "agent_tool_response",
            "detail": {"tool_name": "worker_status", "is_error": False},
        },
    ]
    silent = [r for r in _TRACE if r["ms"] != 300]
    silent.append({"ms": 450, "dir": "recv", "type": "agent_response", "detail": {}})
    assert _worker_status(trace=[*silent, *early]) == "FAIL"


def test_a_stop_that_worked_is_said_and_one_that_failed_is_not() -> None:
    mixed = verify_workers.Cleanup(
        ("a", "b"),
        ("a", "b"),
        ("vox worker stop b failed: exit 1: stop broke",),
        (),
        (),
        ("a",),
    )
    status, why = _cleanup_verdict(mixed)
    assert status == "FAIL"
    assert "left a running; this run stopped it" in why
    assert "left b running and stopping it failed" in why
    assert "left b running; this run stopped it" not in why
    assert why.count("vox worker stop b failed") == 1


def test_a_lookup_and_reply_during_the_stop_turn_are_not_the_status_answer() -> None:
    # The status question (190) goes unanswered; the agent looks the worker up
    # again at the stop request (410) and replies about it (440).
    trace: list[dict[str, object]] = [dict(r) for r in _TRACE if r["ms"] != 300]
    later: list[dict[str, object]] = [
        {
            "ms": 410,
            "dir": "recv",
            "type": "agent_tool_response",
            "detail": {"tool_name": "worker_status", "is_error": False},
        },
        {"ms": 440, "dir": "recv", "type": "agent_response", "detail": {}},
    ]
    trace += later
    assert _worker_status(trace=trace) == "FAIL"


def test_a_status_question_the_judge_never_heard_fails_the_status_check() -> None:
    report = _GOOD.replace("user: Tell me what the worker is doing right now.\n", "")
    judged = verify_judge.Judge(
        report, "", search_key=True, launch_exit=0, trace=_TRACE, cleanup=_CLEAN
    ).verdicts()
    verdict = next(v for v in judged if v.name == "worker status")
    assert verdict.status == "FAIL"
    assert "status question" in verdict.why


def test_caller_turns_that_do_not_match_the_report_fail_the_status_check() -> None:
    assert _worker_status(trace=_TRACE[:-1]) == "FAIL"


def test_the_scripted_status_turn_is_the_one_the_judge_looks_for() -> None:
    asked = verify_judge.STATUS_ASKED
    assert asked.search(verify_script.WORKER_STATUS_TURN)
    assert asked.search("Tell me what the worker's doing right now.")
    assert asked.search("TELL ME WHAT THE WORKER IS DOING")
    assert not asked.search("Please stop the git status worker you just started.")


def test_a_running_worker_is_named_when_its_start_record_was_lost_to_a_bad_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / f"call-{_CALL}.jsonl"
    trace.write_text('{"ms": 1, "type": "agent_resp')  # Half-written, nothing else.
    voxd = _Voxd(trace, {}, {"lost": "ready"})
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: True)
    _stub_script(monkeypatch, tmp_path)
    assert verify_call.main() == 1
    out = capsys.readouterr().out
    assert "FAIL run: trace unreadable" in out
    assert "worker lost" in out
    assert "vox worker stop lost" in out
    assert voxd.stops() == []


def test_an_unconfirmed_stop_is_not_called_a_failed_stop() -> None:
    cleanup = verify_workers.Cleanup(
        ("a",),
        ("a",),
        ("stop exited 0 but its result could not be confirmed (x)",),
        (),
        (),
        (),
        ("a",),
    )
    status, why = _cleanup_verdict(cleanup)
    assert status == "FAIL"
    assert "left a running; this run's stop could not be confirmed" in why
    assert "stopping it failed" not in why


# --- the briefed-call scenarios: a complete and a partial handoff -------------

_HANDOFF_COMPLETE = """\
call ended by agent | 3 tool calls | agent: Goodbye.
agent: Hi, it's Vox. I have the notes on the harbor ferry timetable.
agent: Which ferry should the timetable list first?
user: The second one.
tool: note_handoff({}) -> ok
agent: Got it.
user: Yes.
tool: note_handoff({}) -> ok
agent: Goodbye.
ended by agent
trace: /scratch/call.jsonl
handoff: complete
handoff answer ferry [B] The evening ferry
handoff instruction: print the winter timetable
"""
_HANDOFF_PARTIAL = """\
call ended by caller | 0 tool calls | agent: Which ferry?
agent: Hi, it's Vox. I have the notes on the harbor ferry timetable.
ended by caller
trace: /scratch/call.jsonl
handoff: partial (the caller hung up before the agent closed the call)
handoff unresolved ferry (not discussed): Which ferry should the timetable list first?
"""


def _handoff(
    report: str,
    kind: str,
    trace: list[dict[str, object]] | None = None,
) -> dict[str, str]:
    judge = verify_judge.HandoffJudge(
        report,
        kind,
        question=verify_script.HANDOFF_QUESTION,
        marker=verify_script.HANDOFF_MARKER,
        trace=[] if trace is None else trace,
    )
    return {v.name: v.status for v in judge.verdicts()}


def test_a_complete_handoff_report_passes_every_expectation() -> None:
    assert set(_handoff(_HANDOFF_COMPLETE, "complete").values()) == {"PASS"}


def test_a_partial_handoff_report_passes_every_expectation() -> None:
    verdicts = _handoff(_HANDOFF_PARTIAL, "partial")
    assert set(verdicts.values()) == {"PASS"}
    assert set(verdicts) == {"handoff partial", "unresolved", "ended"}


@pytest.mark.parametrize(
    ("break_it", "failed"),
    [
        (
            (
                "agent: Which ferry should the timetable list first?",
                "agent: What would you like to talk about?",
            ),
            "topic",
        ),
        (("tool: note_handoff({}) -> ok", "tool: x({}) -> ok"), "note"),
        (("handoff: complete", "handoff: partial (x)"), "handoff complete"),
        (("[B]", "[A]"), "answer"),
        (("print the winter", "print the summer"), "correction"),
        (
            ("handoff instruction", "handoff instruction: summer\nhandoff instruction"),
            "correction",
        ),
        (("ended by agent", "ended by caller"), "ended by agent"),
        (("agent: Goodbye.\n", "tool: start_worker({}) -> ok\n"), "no worker"),
    ],
)
def test_each_complete_handoff_expectation_fails_on_its_own_fault(
    break_it: tuple[str, str], failed: str
) -> None:
    report = _HANDOFF_COMPLETE.replace(*break_it)
    verdicts = _handoff(report, "complete")
    assert verdicts[failed] == "FAIL", verdicts


def test_the_openers_topic_alone_does_not_show_the_brief_reached_the_agent() -> None:
    """Voxd speaks the opener itself, so only a later turn proves the agent has it."""
    report = _HANDOFF_COMPLETE.replace(
        "agent: Which ferry should the timetable list first?",
        "agent: What would you like to talk about?",
    )
    assert "the harbor ferry timetable" in report
    assert _handoff(report, "complete")["topic"] == "FAIL"


def test_a_brief_found_in_the_trace_fails_the_complete_handoff() -> None:
    leaked: list[dict[str, object]] = [
        {"detail": {"text": f"x {verify_script.HANDOFF_MARKER} y"}}
    ]
    assert _handoff(_HANDOFF_COMPLETE, "complete", leaked)["brief not in trace"] == (
        "FAIL"
    )


def test_a_missing_trace_cannot_prove_the_brief_stayed_out_of_it() -> None:
    judge = verify_judge.HandoffJudge(
        _HANDOFF_COMPLETE,
        "complete",
        question=verify_script.HANDOFF_QUESTION,
        marker=verify_script.HANDOFF_MARKER,
        trace=None,
    )
    assert {v.name: v.status for v in judge.verdicts()}["brief not in trace"] == "FAIL"


def test_a_partial_handoff_that_says_complete_fails() -> None:
    verdicts = _handoff(_HANDOFF_COMPLETE, "partial")
    assert verdicts["handoff partial"] == "FAIL"
    assert verdicts["unresolved"] == "FAIL"


def test_the_complete_scenario_chooses_instructs_corrects_and_ends_the_call() -> None:
    scenario = verify_script.Scenario.complete()
    spoken = [t.text for t in scenario.plan if t.text]
    assert spoken == [
        "Okay, go ahead.",
        "The second one.",
        "Tell the session to print the summer timetable.",
        "I meant the winter timetable.",
        "Please end the call now.",
    ]
    assert scenario.plan[0].text == ""  # The lead-in: the greeting plays whole.


def test_the_complete_scenario_waits_for_the_question_before_answering() -> None:
    plan = verify_script.Scenario.complete().plan
    assert [(t.text, t.pause_s) for t in plan[:3]] == [
        ("", 6),
        ("Okay, go ahead.", 15),
        ("The second one.", 25),
    ]


def test_the_complete_scenario_is_cut_off_after_its_pauses_and_the_drain() -> None:
    plan = verify_script.Scenario.complete().plan
    assert verify_script.plan_timeout_s(plan, 0.0) == 15 + 25 + 20 + 20 + 20 + 45


def test_the_partial_scenario_says_nothing() -> None:
    assert [t.text for t in verify_script.Scenario.partial().plan if t.text] == []


def test_the_brief_names_a_topic_the_role_text_does_not_hold() -> None:
    brief = verify_script.handoff_brief()
    assert brief["topic"] == "the harbor ferry timetable"
    assert verify_script.HANDOFF_MARKER in str(brief["background"])
    assert verify_script.HANDOFF_MARKER not in str(brief["topic"])
    questions = cast("list[dict[str, object]]", brief["questions"])
    assert [q["id"] for q in questions] == ["ferry"]


def test_a_scenario_with_a_brief_launches_the_call_with_a_brief_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)

    def script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", script)
    scenario = verify_script.Scenario.complete()
    verify_call.CallRun(tmp_path).place(search=False, scenario=scenario)
    command = voxd.scripts()[0]
    brief = Path(command[command.index("--brief") + 1])
    assert json.loads(brief.read_text()) == verify_script.handoff_brief()
    assert command[:2] == [
        "timeout",
        str(verify_script.plan_timeout_s(scenario.plan, 0.0)),
    ]


def test_the_delegation_scenario_launches_without_a_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})
    _place(tmp_path, monkeypatch, voxd)
    assert "--brief" not in voxd.scripts()[0]


def test_main_runs_a_handoff_scenario_and_prints_its_verdicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.launch_out = _HANDOFF_PARTIAL.replace("/scratch/call.jsonl", str(voxd.trace))
    voxd.status_out = voxd.launch_out
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: False)

    def script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", script)
    assert verify_call.main(("partial",)) == 0
    out = capsys.readouterr().out
    assert "PASS partial: handoff partial" in out
    assert "verify-call partial passed" in out


def test_main_stops_at_the_first_scenario_that_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.launch_out = _HANDOFF_COMPLETE.replace("/scratch/call.jsonl", str(voxd.trace))
    voxd.status_out = voxd.launch_out
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: False)

    def script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", script)
    assert verify_call.main(("partial", "complete")) == 1
    assert len(voxd.scripts()) == 1
    assert "verify-call partial FAILED" in capsys.readouterr().out


def test_every_scenario_runs_when_the_tool_is_run_with_no_arguments() -> None:
    assert verify_call.SCENARIOS[:3] == ("delegation", "complete", "partial")


@pytest.mark.parametrize("who", ["caller", "peer"])
def test_a_partial_handoff_after_a_hang_up_passes_the_cut_expectation(who: str) -> None:
    report = _HANDOFF_PARTIAL.replace("ended by caller", f"ended by {who}")
    assert _handoff(report, "partial")["ended"] == "PASS"


def test_an_agent_ended_call_with_a_partial_handoff_fails_the_partial_scenario() -> (
    None
):
    report = _HANDOFF_PARTIAL.replace("ended by caller", "ended by agent")
    report = report.replace("call ended by caller", "call ended by agent")
    assert _handoff(report, "partial")["ended"] == "FAIL"


def test_a_partial_report_that_names_no_end_fails_the_cut_expectation() -> None:
    report = "\n".join(
        x for x in _HANDOFF_PARTIAL.splitlines() if not x.startswith("ended by")
    )
    assert _handoff(report, "partial")["ended"] == "FAIL"


def test_an_unknown_scenario_name_is_a_usage_error_and_places_no_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: False)
    assert verify_call.main(("partial", "partail")) == 2
    assert voxd.scripts() == []
    assert voxd.commands == []
    out = capsys.readouterr().out
    assert "unknown scenario 'partail'" in out
    assert "delegation, complete, partial, seed, history" in out


def test_a_passing_handoff_report_still_fails_when_a_worker_could_not_be_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _Voxd(_trace_file(tmp_path), {}, {})
    voxd.after_code = 1  # The worker list after the call cannot be read.
    voxd.launch_out = _HANDOFF_PARTIAL.replace("/scratch/call.jsonl", str(voxd.trace))
    voxd.status_out = voxd.launch_out
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: False)

    def script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", script)
    assert verify_call.main(("partial",)) == 1
    out = capsys.readouterr().out
    assert "FAIL partial: cleanup" in out
    assert "verify-call partial FAILED: cleanup" in out


# --- the session scenarios: a first-minute question and an older one -----------

_SEED_REPORT = """\
call ended by caller | 0 tool calls | agent: Picking this back up.
agent: Picking this back up. Where we left off: Now run the importer tests.
user: What are we working on right now, and what just happened?
agent: We are porting the harbor ferry importer, and the importer tests pass.
user: Thanks, that is all. Goodbye.
agent: Goodbye.
ended by caller
context: this session
"""
_HISTORY_REPORT = """\
call ended by caller | 1 tool calls | agent: Goodbye.
agent: Picking this back up. Where we left off: Now run the importer tests.
user: What did we decide at the very start about the zeppelin charter line?
agent: One moment.
tool: session_history({}) -> ok
agent: We decided the zeppelin charter line is listed last and marked seasonal.
user: Thanks, that is all. Goodbye.
agent: Goodbye.
ended by caller
context: this session
"""


_SNAPSHOT = cast(
    "HookContextSnapshot",
    {
        "session_started": True,
        "goal": "g",
        "active_files": [],
        "in_flight_tool": None,
        "last_results": [],
        "open_failure": None,
        "last_assistant_message": None,
        "gaps": {
            "highest_seen": 0,
            "missing_ranges": [],
            "missing_count": 0,
            "untracked_through": 0,
        },
        "pending_decision": None,
        "prompt_epoch": 0,
        "turn_seq": 0,
        "last_event_at": 0.0,
    },
)


def _history_trace(*, answer_ms: float) -> list[dict[str, object]]:
    """Return the trace rows of the history call: opener, preamble, tool, answer."""
    return [
        {"ms": 100.0, "type": "agent_response", "detail": {}},
        {"ms": 900.0, "type": "agent_response", "detail": {}},
        {
            "ms": 900.0,
            "type": "client_tool_call",
            "detail": {"tool_name": "session_history"},
        },
        {"ms": answer_ms, "type": "agent_response", "detail": {}},
    ]


def _session_verdicts(
    report: str, kind: str, trace: list[dict[str, object]] | None = None
) -> dict[str, str]:
    judge = verify_judge.SessionJudge(report, kind, trace=trace)
    return {v.name: v.status for v in judge.verdicts()}


def test_the_seed_scenario_asks_a_first_minute_question_of_a_stored_session() -> None:
    scenario = verify_script.Scenario.seed()
    spoken = [t.text for t in scenario.plan if t.text]
    assert spoken[0] == "What are we working on right now, and what just happened?"
    assert scenario.brief is None
    assert scenario.session_id == verify_script.SESSION_ID
    assert scenario.session_events


def test_the_history_scenario_asks_about_something_the_seed_cannot_hold() -> None:
    scenario = verify_script.Scenario.history()
    spoken = [t.text for t in scenario.plan if t.text]
    assert "zeppelin charter line" in spoken[0]
    assert scenario.session_id == verify_script.SESSION_ID


def test_the_old_decision_is_outside_the_seed_and_in_the_stored_session() -> None:
    store = HookExchanges()
    for sequence, event in enumerate(verify_script.session_events(), 1):
        if event["hook_event_name"] == "UserPromptSubmit":
            store.prompt(Utterance(sequence, str(event["prompt"])))
        else:
            store.reply(Utterance(sequence, str(event["last_assistant_message"])))
    kept = store.recent()
    assert "seasonal" in kept[0].reply
    block = SessionBlock.from_snapshot(_SNAPSHOT, kept)
    assert block is not None
    assert "seasonal" not in block.render()
    assert "importer" in block.render()


def test_a_first_minute_question_answered_from_the_seed_passes_every_expectation() -> (
    None
):
    assert set(_session_verdicts(_SEED_REPORT, "seed").values()) == {"PASS"}


def test_an_older_question_answered_after_a_lookup_passes_every_expectation() -> None:
    trace = _history_trace(answer_ms=1_500.0)
    assert set(_session_verdicts(_HISTORY_REPORT, "history", trace).values()) == {
        "PASS"
    }


def test_a_seed_question_that_needed_the_tool_fails_the_no_lookup_expectation() -> None:
    report = _SEED_REPORT.replace(
        "user: Thanks", "tool: session_history({}) -> ok\nuser: Thanks"
    )
    assert _session_verdicts(report, "seed")["no lookup"] == "FAIL"


def test_a_seed_answer_that_never_names_the_work_fails() -> None:
    report = _SEED_REPORT.replace("importer", "thing")
    assert _session_verdicts(report, "seed")["answered from the seed"] == "FAIL"


def test_an_older_question_answered_without_the_tool_fails_the_lookup() -> None:
    report = "\n".join(
        x for x in _HISTORY_REPORT.splitlines() if "session_history" not in x
    )
    assert _session_verdicts(report, "history")["looked it up"] == "FAIL"


def test_an_answer_spoken_before_the_lookup_fails_the_order() -> None:
    trace = _history_trace(answer_ms=500.0)
    verdicts = _session_verdicts(_HISTORY_REPORT, "history", trace)
    assert verdicts["before answering"] == "FAIL"


def test_the_order_is_read_from_the_trace_not_the_report_layout() -> None:
    """The report prints every tool line after the transcript, so it cannot order."""
    report = (
        "\n".join(x for x in _HISTORY_REPORT.splitlines() if "session_history" not in x)
        + "\ntool: session_history({}) -> ok"
    )
    trace = _history_trace(answer_ms=1_500.0)
    assert _session_verdicts(report, "history", trace)["before answering"] == "PASS"


def test_an_unreadable_trace_cannot_prove_the_order() -> None:
    verdicts = _session_verdicts(_HISTORY_REPORT, "history", None)
    assert verdicts["before answering"] == "FAIL"


def test_an_older_answer_that_misses_the_decision_fails() -> None:
    report = _HISTORY_REPORT.replace("seasonal", "unknown")
    trace = _history_trace(answer_ms=1_500.0)
    assert (
        _session_verdicts(report, "history", trace)["answered from history"] == "FAIL"
    )


def test_a_session_scenario_that_started_a_worker_fails() -> None:
    report = _SEED_REPORT.replace(
        "user: Thanks", "tool: start_worker({}) -> ok\nuser: Thanks"
    )
    assert _session_verdicts(report, "seed")["no worker"] == "FAIL"


def test_a_call_that_did_not_know_its_session_fails() -> None:
    report = _SEED_REPORT.replace("context: this session\n", "")
    assert _session_verdicts(report, "seed")["context"] == "FAIL"


def test_a_session_scenario_stores_its_events_and_calls_as_that_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, object]] = []

    async def send_event(payload: dict[str, object], **_: object) -> None:
        sent.append(payload)

    monkeypatch.setattr(verify_call.HookContextClient, "send_event", send_event)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "the-session-running-this-tool")
    voxd = _Voxd(_trace_file(tmp_path, "new"), {}, {"new": "stopped"})
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)

    def write_script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", write_script)
    scenario = verify_script.Scenario.seed()
    verify_call.CallRun(tmp_path).place(search=False, scenario=scenario)
    assert sent, "the scenario's hook events were never sent"
    assert [p["relay_seq"] for p in sent] == list(range(1, len(sent) + 1))
    assert {p["session_id"] for p in sent} == {verify_script.SESSION_ID}
    (options,) = voxd.launch_options
    env = cast("dict[str, str]", options["env"])
    assert env["CLAUDE_CODE_SESSION_ID"] == verify_script.SESSION_ID


def test_the_scenario_names_include_the_session_scenarios() -> None:
    assert verify_call.SCENARIOS == (
        "delegation",
        "complete",
        "partial",
        "seed",
        "history",
        "workers",
        "clear-stop",
    )


def test_the_clear_stop_scenario_asks_about_one_worker_then_says_stop_it() -> None:
    scenario = verify_script.Scenario.clear_stop()
    assert [t.text for t in scenario.plan[2:]] == [
        "How is the git log worker doing?",
        "Stop it.",
        "Stop the git status worker.",
        "That is all. Goodbye.",
    ]
    assert not any(step.unclear for step in scenario.steps)


def test_a_clear_stop_call_is_placed_by_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    call = two_workers().user("How is the git log worker doing?").agent("Finished.")
    call.user("Stop it.").stop("bbbb2222").agent("Stopped it.")
    _repeated(monkeypatch, tmp_path, rest(call))
    code = _run_rounds(1, "clear-stop")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "totals clear-stop: calls asked for 1, placed 1, judged 1, passed 1" in out


# --- the same scenario, placed several times ------------------------------------

_TWO = {"aaaa1111": "stopped", "bbbb2222": "stopped"}


def _good_workers_call() -> SpokenCall:
    return rest(which_one(two_workers().user("Stop it.").agent("Which one?")))


def _repeated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, call: SpokenCall
) -> _Voxd:
    """Return a voxd on which each placed call is *call* and starts two workers."""
    trace = tmp_path / f"call-{_CALL}.jsonl"
    trace.write_text("".join(json.dumps(row) + "\n" for row in call.trace))
    voxd = _Voxd(trace, {}, {})
    voxd.starts = dict(_TWO)
    voxd.launch_out = f"{call.report}\ntrace: {trace}\n"
    voxd.status_out = voxd.launch_out
    monkeypatch.setattr(verify_call.subprocess, "run", voxd)
    monkeypatch.setattr(verify_workers.subprocess, "run", voxd)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setattr(verify_call, "_search_configured", lambda: False)

    def script(self: object, plan: list[object]) -> Path:
        return tmp_path / "script.jsonl"

    monkeypatch.setattr(verify_call.CallRun, "_write_script", script)
    return voxd


def _run_rounds(repeat: int, *names: str) -> int:
    words = ["--repeat", str(repeat), *(names or ("workers",))]
    return int(verify_call._from_command_line(words))


def test_a_repeated_scenario_goes_on_after_a_failure_and_adds_up_its_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    call = which_one(two_workers().user("Stop it.").agent("Which one?"))
    call.user("Stop the git status worker.").agent("The git status worker, right?")
    call.user("That is all. Goodbye.").hang_up()
    voxd = _repeated(monkeypatch, tmp_path, call)
    assert _run_rounds(3) == 1
    assert len(voxd.scripts()) == 3
    assert capsys.readouterr().out.splitlines()[-1] == (
        "totals workers: calls asked for 3, placed 3, judged 3, passed 0; 15 turns: "
        "acted 9, asked which 3, asked first 3, asked to confirm 0, "
        "no action 0, wrong 0, guessed 0, "
        "not judged 0; beside them: asked after acting 0, late actions 0, "
        "duplicates 0, actions outside the turns 0"
    )


def test_each_round_starts_without_the_workers_of_the_round_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.before["mine0000"] = "stopped"
    voxd.after["mine0000"] = "stopped"
    code = _run_rounds(3)
    assert code == 0, capsys.readouterr().out
    # The last round's workers stay, and so does one that was there before.
    assert voxd.discards() == ["aaaa1111", "bbbb2222"] * 2


def test_one_good_round_passes_discards_nothing_and_prints_its_totals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    code = _run_rounds(1)
    out = capsys.readouterr().out
    assert code == 0, out
    assert "totals workers: calls asked for 1, placed 1, judged 1, passed 1" in out
    assert voxd.discards() == []


def test_all_turns_of_a_call_that_cannot_be_judged_are_counted_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    call = rest(which_one(two_workers().user("Top hat.").agent("Sorry?")))
    _repeated(monkeypatch, tmp_path, call)
    assert _run_rounds(1) == 1
    out = capsys.readouterr().out
    assert "FAIL workers: turns: not judged" in out
    totals = out.splitlines()[-1]
    assert "asked for 1, placed 1, judged 0, passed 0; 5 turns: " in totals
    assert "not judged 5;" in totals


def test_a_repeat_stops_when_a_worker_could_not_be_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.retire_code = 1
    assert _run_rounds(3) == 1
    assert len(voxd.scripts()) == 1
    out = capsys.readouterr().out
    assert "FAIL repeat: stopped after workers: vox worker retire aaaa1111" in out
    assert "asked for 3, placed 1, judged 1, passed 1; 5 turns: " in out


def test_a_repeat_stops_when_a_worker_could_not_be_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.starts["bbbb2222"] = "ready"
    voxd.stop_worker_code = 1
    assert _run_rounds(3) == 1
    assert len(voxd.scripts()) == 1
    assert voxd.discards() == []
    assert "FAIL repeat: stopped after workers: " in capsys.readouterr().out


def test_a_repeat_stops_at_a_worker_it_cannot_prove_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.starts["cccc3333"] = "ready"
    assert _run_rounds(3) == 1
    assert len(voxd.scripts()) == 1
    assert voxd.stops() == []
    assert voxd.discards() == []
    out = capsys.readouterr().out
    assert "FAIL workers: cleanup: worker cccc3333" in out
    assert "stop it by hand with: vox worker stop cccc3333" in out


def test_a_repeat_never_touches_a_worker_that_existed_before_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.before["bbbb2222"] = "ready"
    voxd.starts = {"aaaa1111": "stopped", "bbbb2222": "ready"}
    assert _run_rounds(3) == 1
    assert (voxd.stops(), voxd.discards()) == ([], [])
    assert len(voxd.scripts()) == 1
    out = capsys.readouterr().out
    assert "FAIL repeat: stopped after workers: worker bbbb2222 existed before" in out


def test_a_repeat_discards_nothing_after_a_launch_that_hung_beside_another_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    hung = _hung_beside_another_call(tmp_path)
    voxd.launch_code, voxd.launch_out = 124, ""
    voxd.starts, voxd.status_out = hung.starts, hung.status_out
    assert _run_rounds(3) == 1
    assert (voxd.stops(), voxd.discards(), voxd.call_stops()) == ([], [], [])
    assert len(voxd.scripts()) == 1
    assert "FAIL repeat: stopped after workers" in capsys.readouterr().out


def test_a_scripted_call_fails_when_its_agent_left_a_worker_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.starts["bbbb2222"] = "ready"
    assert _run_rounds(1) == 1
    assert voxd.stops() == ["bbbb2222"]
    assert "left bbbb2222 running; this run stopped it" in capsys.readouterr().out


def test_a_repeat_stops_when_a_call_cannot_be_set_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.before_code = 1  # The worker list cannot be read before the call.
    assert _run_rounds(3) == 4
    out = capsys.readouterr().out
    assert out.count("FAIL setup: ") == 1
    assert "FAIL repeat" not in out  # No call was placed, so no worker is in doubt.
    assert "asked for 3, placed 0, judged 0, passed 0; 0 turns: " in out


@pytest.mark.parametrize("missing", ["speech", "launch"])
def test_a_call_that_was_never_launched_is_not_counted_as_placed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    missing: str,
) -> None:
    def no_speech(self: object, plan: list[object]) -> Path:
        raise subprocess.CalledProcessError(1, ["espeak-ng"])

    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    voxd.starts, voxd.launch_raises = {}, FileNotFoundError("timeout")
    if missing == "speech":
        monkeypatch.setattr(verify_call.CallRun, "_write_script", no_speech)
    assert _run_rounds(3) == 4
    out = capsys.readouterr().out
    assert out.count("FAIL setup: the call could not be run") == 1
    assert "asked for 3, placed 0, judged 0, passed 0; 0 turns: " in out


def test_a_scenario_that_was_never_reached_is_printed_with_no_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    call = rest(which_one(two_workers().user("Stop it.").agent("Stop it, then?")))
    _repeated(monkeypatch, tmp_path, call)
    assert _run_rounds(1, "workers", "partial", "complete") == 1
    *_, workers, partial, complete = capsys.readouterr().out.splitlines()
    assert "placed 1, judged 1, passed 0; 5 turns: acted 4" in workers
    assert partial == "totals partial: calls asked for 1, placed 0, passed 0"
    assert "placed 0, judged 0, passed 0; 0 turns: " in complete


def test_a_passing_call_prints_what_was_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    call = _good_workers_call()
    _repeated(monkeypatch, tmp_path, call)
    assert _run_rounds(1) == 0
    said = [x for x in call.report.splitlines() if x.startswith(("agent: ", "user: "))]
    assert "\n".join(["--- transcript ---", *said]) in capsys.readouterr().out


def test_a_recap_is_any_reply_after_the_answer_that_names_the_choice() -> None:
    before = (
        "agent: A, the morning ferry, or B, the evening one?\nuser: The second one."
    )
    silent = f"{before}\nagent: Got it.\n"
    assert verify_call.recap_of(silent).endswith("name the choice: none")
    recap = "agent: So: the evening ferry first."
    assert verify_call.recap_of(silent + recap).endswith(f"choice: {[recap]}")


_REGISTERED = "registered agent 0123456789ab (a brief's own wording is not covered)"


@pytest.mark.parametrize(
    ("stored", "printed"),
    [
        ('{"configuration_hash": "0123456789abcdef"}', _REGISTERED),
        ("{}", "unknown, the registration has no hash"),
        ("{", "unknown, no registration beside the trace (JSONDecodeError)"),
        (None, "unknown, no registration beside the trace (FileNotFoundError)"),
    ],
)
def test_the_measured_prompt_is_named_from_the_registration_beside_the_trace(
    tmp_path: Path,
    stored: str | None,  # None: voxd keeps no registration there.
    printed: str,
) -> None:
    if stored is not None:
        (tmp_path / "voice-agent.json").write_text(stored)
    trace = tmp_path / "calls" / "call-1.jsonl"
    assert verify_call.prompt_of(f"trace: {trace}") == printed


def test_a_discard_gets_the_time_a_retire_may_take(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voxd = _repeated(monkeypatch, tmp_path, _good_workers_call())
    _run_rounds(2)
    retire = next(c for c in voxd.commands if c[3:5] == ["worker", "retire"])
    assert retire == [
        *("timeout", str(WorkerDeadlines.RETIRE), "vox", "worker", "retire"),
        *("aaaa1111", "--force"),
    ]


def test_the_speech_tool_is_named_once_before_the_first_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _repeated(monkeypatch, tmp_path, _good_workers_call())
    _run_rounds(2)
    out = capsys.readouterr().out
    assert out.splitlines()[1] == "the caller speaks through say"
    assert out.count("speaks through") == 1


@pytest.mark.parametrize("rounds", ["0", "-1", "x"])
def test_a_repeat_that_is_not_a_positive_number_is_a_usage_error(rounds: str) -> None:
    with pytest.raises(SystemExit) as stopped:
        verify_call._from_command_line(["--repeat", rounds])
    assert stopped.value.code == 2


# --- where the check may run, and with what voice -----------------------------


def _only(*tools: str) -> Callable[[str], str | None]:
    return lambda tool: f"/bin/{tool}" if tool in tools else None


def test_an_installed_voxd_on_port_8421_is_accepted_and_named_without_its_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A live call stops the run just after the voxd is first asked anything.
    recorder = _Recorder(_LIVE)
    monkeypatch.setattr(verify_call.subprocess, "run", recorder)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setenv("VOXD_HOST", "voxd.example")
    monkeypatch.setenv("VOXD_PORT", "8421")
    monkeypatch.setenv("VOXD_TOKEN", "not-to-be-printed")
    assert verify_call.main(("workers",)) == 3
    assert len(recorder.commands) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "calling through voxd at voxd.example:8421"
    assert "not-to-be-printed" not in out


def test_without_a_port_variable_the_published_port_is_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(verify_call.subprocess, "run", _Recorder(_LIVE))
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.delenv("VOXD_PORT")
    monkeypatch.setattr(RunFiles, "port", lambda: 8421)
    assert verify_call.main(("workers",)) == 3
    assert "voxd at 127.0.0.1:8421\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("variable", "said"),
    [("", "voxd is not running"), ("84x21", "VOXD_PORT=")],
)
def test_no_voxd_to_be_found_is_a_setup_failure_before_any_command_runs(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
    said: str,
) -> None:
    recorder = _Recorder(_LIVE)
    monkeypatch.setattr(verify_call.subprocess, "run", recorder)
    monkeypatch.setattr(verify_call.shutil, "which", _which)
    monkeypatch.setenv("VOXD_PORT", variable)
    monkeypatch.setattr(RunFiles, "port", lambda: None)
    assert verify_call.main(("workers",)) == 2
    assert recorder.commands == []
    out = capsys.readouterr().out
    assert out.startswith("FAIL setup: ")
    assert said in out


def test_no_speech_tool_is_a_setup_failure_that_names_both(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(verify_call.shutil, "which", _only("ffmpeg", "vox", "timeout"))
    assert verify_call.main(("workers",)) == 2
    assert "missing a speech tool (say or espeak-ng)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("installed", "command"),
    [(("say", "espeak-ng"), ["say", "-o"]), (("espeak-ng",), ["espeak-ng", "-w"])],
)
def test_the_callers_voice_is_the_speech_tool_that_is_installed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    installed: tuple[str, ...],
    command: list[str],
) -> None:
    recorder = _Recorder("")
    monkeypatch.setattr(verify_call.subprocess, "run", recorder)
    monkeypatch.setattr(verify_call.shutil, "which", _only(*installed))
    verify_call.CallRun(tmp_path)._pcm(0, "Stop it.", 1)
    spoken, converted = recorder.commands
    assert spoken[:2] == command
    assert spoken[3] == "Stop it."
    assert spoken[2] in converted

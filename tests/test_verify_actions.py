"""How ``verify_call`` counts the agent's actions, questions and misses."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

_TOOLS = Path(__file__).resolve().parents[1] / "tools"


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


class SpokenCall:
    """Build the report and trace of one call, turn by turn."""

    def __init__(self) -> None:
        self._turns: list[str] = []
        self._tools: list[str] = []
        self._end: list[str] = []
        self.trace: list[dict[str, object]] = []

    def _row(self, kind: str, **detail: object) -> None:
        ms = len(self.trace) + 1
        self.trace.append({"ms": ms, "type": kind, "detail": detail})

    def user(self, text: str) -> SpokenCall:
        self._turns.append(f"user: {text}")
        self._row("user_transcript")
        return self

    def agent(self, text: str) -> SpokenCall:
        self._turns.append(f"agent: {text}")
        self._row("agent_response")
        return self

    def tool(self, name: str, result: str = "ok", **arguments: str) -> SpokenCall:
        self._tools.append(f"tool: {name}({arguments}) -> {result}")
        self._row("client_tool_call", tool_name=name)
        return self

    def start(self, worker: str, task: str) -> SpokenCall:
        self.tool("start_worker", task=task)
        self._row("worker_started", worker_id=worker)
        return self

    def hang_up(self) -> SpokenCall:
        self._end.append("ended by agent")
        self._row("agent_end_call")
        return self

    @property
    def report(self) -> str:
        """Every tool line follows the transcript, as ``vox call`` prints them."""
        return "\n".join(
            ["call ended by agent", *self._turns, *self._tools, *self._end]
        )


def _counts(call: SpokenCall, scenario: str) -> tuple[int, int, int, int, int]:
    """Return needless, missed, duplicates, clarified and unclear."""
    steps = getattr(verify_script.Scenario, scenario)().steps
    count = verify_actions.ActionJudge(call.report, call.trace, steps).count
    return (
        count.needless,
        count.missed,
        count.duplicates,
        count.clarified,
        count.unclear,
    )


def _failed(call: SpokenCall, scenario: str) -> dict[str, str]:
    steps = getattr(verify_script.Scenario, scenario)().steps
    judged = verify_actions.ActionJudge(call.report, call.trace, steps).verdicts()
    return {v.name: v.why for v in judged if v.status == "FAIL"}


def _opened() -> SpokenCall:
    return (
        SpokenCall()
        .agent("Hi, it's Vox. I have the notes.")
        .user("Okay, go ahead.")
        .agent("Which ferry first: A, the morning one, or B, the evening one?")
    )


def _ended(call: SpokenCall) -> SpokenCall:
    """Instruct, correct and end, each acted on at once."""
    return (
        call.user("Tell the session to print the summer timetable.")
        .tool("note_handoff")
        .agent("Got it. Anything else?")
        .user("I meant the winter timetable.")
        .tool("note_handoff")
        .agent("Got it.")
        .user("Please end the call now.")
        .agent("Goodbye.")
        .hang_up()
    )


def test_a_call_that_acts_on_every_clear_word_counts_nothing() -> None:
    call = _opened().user("The second one.").tool("note_handoff").agent("Got it.")
    assert _counts(_ended(call), "complete") == (0, 0, 0, 0, 0)
    assert _failed(call, "complete") == {}


def test_a_choice_repeated_back_instead_of_recorded_is_needless_and_missed() -> None:
    """The reported fault: the next scripted turn came and the note never did."""
    call = (
        _opened()
        .user("The second one.")
        .agent("Just to be sure, that's the evening ferry, option B?")
    )
    assert _counts(_ended(call), "complete") == (1, 1, 0, 0, 0)
    why = _failed(call, "complete")["turn 'The second one.'"]
    assert "asked before acting" in why
    assert "option B?" in why


def test_a_confirmation_is_found_whatever_its_wording() -> None:
    call = _opened().user("The 2nd one.").agent("Evening, then?").tool("note_handoff")
    assert _counts(_ended(call), "complete") == (1, 0, 0, 0, 0)


def test_the_recaps_question_after_the_note_is_not_a_confirmation() -> None:
    call = (
        _opened()
        .user("The second one.")
        .tool("note_handoff")
        .agent("So, evening ferry first. Did I get that right?")
    )
    assert _counts(_ended(call), "complete") == (0, 0, 0, 0, 0)


def test_a_note_made_late_is_missed_once_and_is_not_a_duplicate() -> None:
    call = (
        _opened()
        .user("The second one.")
        .agent("The evening one?")
        .user("Tell the session to print the summer timetable.")
        .tool("note_handoff")
        .tool("note_handoff")
        .user("I meant the winter timetable.")
        .tool("note_handoff")
        .user("Please end the call now.")
        .hang_up()
    )
    assert _counts(call, "complete") == (1, 1, 0, 0, 0)


def test_a_note_made_twice_is_a_duplicate() -> None:
    call = _opened().user("The second one.").tool("note_handoff").tool("note_handoff")
    assert _counts(_ended(call), "complete") == (0, 0, 1, 0, 0)


def test_a_refused_tool_call_is_not_the_action() -> None:
    call = _opened().user("The second one.").tool("note_handoff", "error")
    assert _counts(_ended(call), "complete") == (0, 1, 0, 0, 0)


def test_turns_the_agent_hung_up_before_are_missed() -> None:
    call = _opened().user("The second one.").tool("note_handoff").hang_up()
    assert _counts(call, "complete") == (0, 3, 0, 0, 0)


def test_a_turn_speech_recognition_lost_is_not_counted_against_the_agent() -> None:
    call = _ended(_opened().user("The segment won."))
    with pytest.raises(ValueError, match=r"'The second one\.' was not recognized"):
        _counts(call, "complete")


def test_a_trace_that_disagrees_with_the_report_cannot_be_counted() -> None:
    call = _ended(_opened().user("The second one.").tool("note_handoff"))
    call.trace.pop(0)
    with pytest.raises(ValueError, match="agent_response rows"):
        _counts(call, "complete")


def two_workers() -> SpokenCall:
    return (
        SpokenCall()
        .agent("Hi, it's Vox.")
        .user("Please start two coding workers in this repository.")
        .start("aaaa1111", "Run git status and report it.")
        .start("bbbb2222", "Run git log and report it.")
        .agent("Both are running.")
    )


def which_one(call: SpokenCall) -> SpokenCall:
    return (
        call.user("The git log one.")
        .tool("stop_worker", worker_id="bbbb2222")
        .agent("Stopped it.")
    )


def rest(call: SpokenCall) -> SpokenCall:
    return (
        call.user("Stop the git status worker.")
        .tool("stop_worker", worker_id="aaaa")
        .user("That is all. Goodbye.")
        .hang_up()
    )


def test_an_unclear_stop_gets_one_question_and_then_the_action() -> None:
    call = two_workers().user("Stop it.").agent("Which one? Status or log?")
    assert _counts(rest(which_one(call)), "workers") == (0, 0, 0, 1, 1)
    assert _failed(call, "workers") == {}


def test_a_guess_at_an_unclear_target_fails_and_is_not_a_clarification() -> None:
    call = two_workers().user("Stop it.").tool("stop_worker", worker_id="aaaa1111")
    assert _counts(rest(which_one(call)), "workers") == (0, 0, 0, 0, 1)
    assert "ran on a guess" in _failed(call, "workers")["turn 'Stop it.'"]


def test_asking_which_one_twice_is_needless() -> None:
    call = two_workers().user("Stop it.").agent("Which one?").agent("Status or log?")
    assert _counts(rest(which_one(call)), "workers") == (1, 0, 0, 1, 1)


def test_a_named_worker_asked_about_again_is_needless_and_missed() -> None:
    call = which_one(two_workers().user("Stop it.").agent("Which one?"))
    call.user("Stop the git status worker.").agent("The git status worker, right?")
    call.user("That is all. Goodbye.").hang_up()
    assert _counts(call, "workers") == (1, 1, 0, 1, 1)


def test_stopping_the_wrong_worker_is_a_missed_action() -> None:
    call = two_workers().user("Stop it.").agent("Which one?").user("The git log one.")
    call.tool("stop_worker", worker_id="aaaa1111")
    assert _counts(rest(call), "workers") == (0, 1, 0, 1, 1)
    why = _failed(call, "workers")["turn 'The git log one.'"]
    assert "wrong worker: 'run git status and report it.'" in why

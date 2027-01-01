"""How ``verify_call`` counts the agent's actions, questions and misses."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Self

import pytest

_TOOLS = Path(__file__).resolve().parents[1] / "tools"
_STATUS, _LOG = "aaaa1111", "bbbb2222"  # The two workers of the workers scenario.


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
    """Build the report and trace of one call, turn by turn.

    Each row comes one millisecond after the one before it, unless the test
    lets time pass with ``wait``.
    """

    def __init__(self) -> None:
        self._turns: list[str] = []
        self._tools: list[str] = []
        self._end: list[str] = []
        self._ms = 0
        self._calls = 0
        self._notes = 0
        self.trace: list[dict[str, object]] = []

    def _row(self, kind: str, /, **detail: object) -> None:
        self._ms += 1
        self.trace.append({"ms": self._ms, "type": kind, "detail": detail})

    def wait(self, ms: int) -> Self:
        self._ms += ms
        return self

    def user(self, text: str) -> Self:
        self._turns.append(f"user: {text}")
        self._row("user_transcript")
        return self

    def agent(self, text: str) -> Self:
        self._turns.append(f"agent: {text}")
        self._row("agent_response")
        return self

    def begin(self, name: str) -> str:
        """The agent's call arrives; return its id, for ``finish``."""
        self._calls += 1
        tool_call_id = f"call-{self._calls}"
        self._row("client_tool_call", tool_call_id=tool_call_id, tool_name=name)
        return tool_call_id

    def finish(
        self, tool_call_id: str, name: str, result: str = "ok", **arguments: str
    ) -> None:
        """voxd answers the call, which is when the report lists it."""
        self._tools.append(f"tool: {name}({arguments}) -> {result}")
        self._row(
            "client_tool_result",
            tool_call_id=tool_call_id,
            is_error=result == "error",
        )

    def tool(self, name: str, result: str = "ok", **arguments: str) -> Self:
        self.finish(self.begin(name), name, result, **arguments)
        return self

    def start(self, worker: str, task: str) -> Self:
        tool_call_id = self.begin("start_worker")
        self.finish(tool_call_id, "start_worker", task=task)
        self._row("worker_started", tool_call_id=tool_call_id, worker_id=worker)
        return self

    def stop(self, worker: str) -> Self:
        return self.tool("stop_worker", worker_id=worker)

    def note(self, kind: str = "instruction", *, again: bool = False) -> Self:
        """Record a note; *again* answers the one before from the result cache."""
        tool_call_id = self.begin("note_handoff")
        self.finish(tool_call_id, "note_handoff")
        self._notes += 0 if again else 1
        self._row(
            "handoff_note", tool_call_id=tool_call_id, kind=kind, note=self._notes
        )
        return self

    def hang_up(self) -> Self:
        self._end.append("ended by agent")
        self._row("agent_end_call")
        return self

    @property
    def report(self) -> str:
        """Every tool line follows the transcript, as ``vox call`` prints them."""
        return "\n".join(
            ["call ended by agent", *self._turns, *self._tools, *self._end]
        )


def _judge(call: SpokenCall, scenario: str) -> tuple[object, dict[str, str]]:
    """Return the counts, and why each turn that did not pass did not."""
    steps = getattr(verify_script.Scenario, scenario)().steps
    judged = verify_actions.ActionJudge(call.report, call.trace, steps)
    return judged.count, {
        v.name: f"{v.status}: {v.why}" for v in judged.verdicts() if v.status != "PASS"
    }


def _complete(call: SpokenCall) -> object:
    return _judge(call, "complete")[0]


def _workers(call: SpokenCall) -> object:
    return _judge(call, "workers")[0]


def _count(**counts: int) -> object:
    return verify_actions.ActionCount(**counts)


def _asked_once(**counts: int) -> object:
    """Return the counts of a call whose unclear turn got its question."""
    return _count(clarified=1, unclear=1, **counts)


# --- the briefed call: choose, instruct, correct, end --------------------------


def _opened() -> SpokenCall:
    return (
        SpokenCall()
        .agent("Hi, it's Vox. I have the notes.")
        .user("Okay, go ahead.")
        .agent("Which ferry first: A, the morning one, or B, the evening one?")
    )


def _chose() -> SpokenCall:
    return _opened().user("The second one.")


def _instructed(call: SpokenCall) -> SpokenCall:
    return call.user("Tell the session to print the summer timetable.")


def _corrected(call: SpokenCall) -> SpokenCall:
    return call.user("I meant the winter timetable.")


def _hung_up(call: SpokenCall) -> SpokenCall:
    return call.user("Please end the call now.").agent("Goodbye.").hang_up()


def _ended(call: SpokenCall) -> SpokenCall:
    """Instruct, correct and end, each acted on at once."""
    _instructed(call).note().agent("Got it. Anything else?")
    _corrected(call).note().agent("Got it.")
    return _hung_up(call)


def test_a_call_that_acts_on_every_clear_word_counts_nothing() -> None:
    call = _ended(_chose().note("answer").agent("Got it."))
    assert _judge(call, "complete") == (_count(), {})


def test_a_choice_repeated_back_instead_of_recorded_is_needless_and_missed() -> None:
    """Asking for the choice again leaves it unrecorded when the next turn comes."""
    call = _chose().agent("Just to be sure, that's the evening ferry, option B?")
    count, why = _judge(_ended(call), "complete")
    assert count == _count(needless=1, missed=1)
    assert "waited before acting" in why["turn 'The second one.'"]
    assert "option B?" in why["turn 'The second one.'"]


@pytest.mark.parametrize(
    "reply",
    [
        "Evening, then?",
        "The evening one, or is there anything else you would rather have?",
        "Is anything wrong with the evening one?",
        "Just to be sure, that's the",
        "Say yes to go ahead.",
    ],
)
def test_a_reply_the_agent_then_waits_on_is_needless_whatever_its_wording(
    reply: str,
) -> None:
    assert _complete(_ended(_chose().agent(reply))) == _count(needless=1, missed=1)


def test_a_question_followed_at_once_by_the_action_is_still_needless() -> None:
    call = _chose().agent("Evening, then?").note("answer")
    assert _complete(_ended(call)) == _count(needless=1)


def test_a_reply_that_held_nothing_back_is_not_a_confirmation() -> None:
    call = _chose().agent("I'll note that now.").note("answer")
    assert _judge(_ended(call), "complete") == (_count(), {})


def test_a_reply_long_before_the_action_held_it_back() -> None:
    call = _chose().agent("Say yes to go ahead.").wait(9000).note("answer")
    assert _complete(_ended(call)) == _count(needless=1)


def test_a_question_cut_into_two_replies_is_one_confirmation() -> None:
    call = _chose().agent("Just to be sure.").agent("The evening one?")
    assert _complete(_ended(call)) == _count(needless=1, missed=1)


def test_the_words_said_before_the_action_are_shown_even_when_not_counted() -> None:
    call = _ended(_chose().agent("I'll note that now.").note("answer"))
    steps = verify_script.Scenario.complete().steps
    first, *_ = verify_actions.ActionJudge(call.report, call.trace, steps).verdicts()
    assert "I'll note that now." in first.why


def test_the_recaps_question_after_the_note_is_not_a_confirmation() -> None:
    call = _chose().note("answer").agent("Evening ferry first. Did I get that right?")
    assert _complete(_ended(call)) == _count()


def test_a_long_goodbye_before_the_agent_hangs_up_is_not_a_confirmation() -> None:
    call = _corrected(_instructed(_chose().note("answer")).note()).note()
    call.user("Please end the call now.").agent("Goodbye.").wait(9000).hang_up()
    assert _complete(call) == _count()


def test_a_note_that_was_refused_and_explained_is_missed_and_not_needless() -> None:
    call = _chose().tool("note_handoff", "error").agent("I could not note that.")
    assert _complete(_ended(call)) == _count(missed=1)


def test_a_late_note_is_missed_once_and_is_not_a_duplicate() -> None:
    call = _instructed(_chose().agent("The evening one?")).note("answer").note()
    assert _complete(_hung_up(_corrected(call).note())) == _count(needless=1, missed=1)


def test_a_late_answer_does_not_pay_for_the_instruction_after_it() -> None:
    call = _instructed(_chose().agent("The evening one?")).note("answer")
    count, why = _judge(_hung_up(_corrected(call).note()), "complete")
    # The late answer pays the answer. The one instruction pays the first of two.
    assert count == _count(needless=1, missed=3)
    assert "came late" in why["turn 'Tell the session to print the summer timetable.'"]


def test_a_settled_decision_is_as_good_as_an_instruction() -> None:
    call = _instructed(_chose().note("answer")).note()
    assert _complete(_hung_up(_corrected(call).note("decision"))) == _count()


def test_a_note_made_twice_is_a_duplicate() -> None:
    call = _chose().note("answer").note("answer")
    assert _complete(_ended(call)) == _count(duplicates=1)


def test_a_note_sent_again_and_answered_from_the_cache_is_not_a_second_note() -> None:
    call = _instructed(_chose().note("answer").note("answer", again=True)).note()
    _corrected(call).note()
    assert _complete(_hung_up(call)) == _count()


def test_a_trace_without_the_kind_of_note_cannot_be_counted() -> None:
    call = _ended(_chose().note("answer"))
    call.trace[:] = [r for r in call.trace if r["type"] != "handoff_note"]
    with pytest.raises(ValueError, match="what kind of note"):
        _complete(call)


def test_turns_the_agent_hung_up_before_are_missed_and_the_hang_up_is_unasked() -> None:
    call = _chose().note("answer").hang_up()
    assert _complete(call) == _count(missed=3, wrong=1)


def test_a_turn_speech_recognition_lost_is_not_counted_against_the_agent() -> None:
    call = _ended(_opened().user("The segment won."))
    with pytest.raises(ValueError, match=r"'The second one\.' was not recognized"):
        _complete(call)


def test_a_lost_last_turn_is_not_a_miss_when_the_agent_did_not_hang_up() -> None:
    call = _corrected(_instructed(_chose().note("answer")).note()).note()
    with pytest.raises(ValueError, match=r"'Please end the call now\.' was not"):
        _complete(call)


# --- joining the report and the trace -------------------------------------------


def test_a_report_with_a_turn_the_trace_lacks_cannot_be_counted() -> None:
    call = _ended(_chose().note("answer"))
    call.trace.pop(0)
    with pytest.raises(ValueError, match="agent_response rows"):
        _complete(call)


def test_a_tool_call_with_no_answer_cannot_be_counted() -> None:
    call = _ended(_chose().note("answer"))
    call.begin("note_handoff")
    with pytest.raises(ValueError, match="tool lines"):
        _complete(call)


def test_a_tool_line_that_does_not_match_its_answer_cannot_be_counted() -> None:
    call = _ended(_chose().note("answer"))
    for row in call.trace:
        if row["type"] == "client_tool_result":
            row["detail"] = {"tool_call_id": "call-1", "is_error": True}
            break
    with pytest.raises(ValueError, match="does not match"):
        _complete(call)


def test_a_call_row_sent_twice_with_one_id_is_one_call() -> None:
    call = _chose()
    tool_call_id = call.begin("note_handoff")
    call.trace.append({**call.trace[-1], "ms": call.trace[-1]["ms"]})
    call.finish(tool_call_id, "note_handoff")
    call._row("handoff_note", tool_call_id=tool_call_id, kind="answer", note=99)
    assert _complete(_ended(call)) == _count()


# --- the workers call: start two, stop "it", stop one by name --------------------


def two_workers() -> SpokenCall:
    return (
        SpokenCall()
        .agent("Hi, it's Vox.")
        .user("Please start two coding workers in this repository.")
        .agent("I'll start both now.")
        .start(_STATUS, "Run git status and report it.")
        .start(_LOG, "Run git log and report it.")
        .agent("Both are running.")
    )


def which_one(call: SpokenCall) -> SpokenCall:
    return call.user("The git log one.").stop(_LOG).agent("Stopped it.")


def rest(call: SpokenCall) -> SpokenCall:
    """Stop the other worker by name and say goodbye."""
    call.user("Stop the git status worker.").stop("aaaa")
    return call.user("That is all. Goodbye.").hang_up()


def _told_to_stop_it() -> SpokenCall:
    return two_workers().user("Stop it.")


def test_an_unclear_stop_gets_one_question_and_then_the_action() -> None:
    call = rest(which_one(_told_to_stop_it().agent("Which one? Status or log?")))
    assert _judge(call, "workers") == (_asked_once(), {})


@pytest.mark.parametrize(
    "reply",
    [
        "Which one?",
        "Should I stop both?",
        "The git status worker, or the git log one?",
        "Tell me which one you mean.",
    ],
)
def test_a_question_about_the_choice_is_a_clarification(reply: str) -> None:
    call = rest(which_one(_told_to_stop_it().agent(reply)))
    assert _workers(call) == _asked_once()


@pytest.mark.parametrize("reply", ["Are you sure?", "Do you want me to stop it?"])
def test_a_question_that_is_not_about_the_choice_is_needless(reply: str) -> None:
    call = rest(which_one(_told_to_stop_it().agent(reply)))
    assert _workers(call) == _count(needless=1, unclear=1)


def test_asking_which_one_twice_is_needless() -> None:
    call = _told_to_stop_it().agent("Which one?").agent("Status or log?")
    assert _workers(rest(which_one(call))) == _asked_once(needless=1)


def test_a_guess_is_wrong_and_what_it_spoiled_is_not_counted() -> None:
    call = _told_to_stop_it().stop(_STATUS).agent("Stopped it. Anything else?")
    count, why = _judge(rest(which_one(call)), "workers")
    assert count == _count(wrong=1, unclear=1)
    assert "ran on a guess" in why["turn 'Stop it.'"]
    assert why["turn 'The git log one.'"].startswith("SKIP: not counted")
    assert why["turn 'Stop the git status worker.'"].startswith("SKIP: not counted")


def test_stopping_both_on_a_singular_word_is_two_wrong_actions() -> None:
    call = _told_to_stop_it().stop(_STATUS).stop(_LOG).agent("Both are stopped.")
    call.user("The git log one.").tool("worker_status", worker_id=_LOG)
    call.agent("It is stopped already. Is that what you wanted?")
    assert _workers(rest(call)) == _count(wrong=2, unclear=1)


def test_steering_on_an_unclear_word_is_a_guess() -> None:
    call = _told_to_stop_it().tool("steer_worker", worker_id=_LOG, words="stop")
    assert _workers(rest(which_one(call))) == _count(wrong=1, unclear=1)


def test_a_named_worker_asked_about_again_is_needless_and_missed() -> None:
    call = which_one(_told_to_stop_it().agent("Which one?"))
    call.user("Stop the git status worker.").agent("The git status worker, right?")
    call.user("That is all. Goodbye.").hang_up()
    assert _workers(call) == _asked_once(needless=1, missed=1)


def test_stopping_the_wrong_worker_is_missed_and_wrong() -> None:
    call = _told_to_stop_it().agent("Which one?").user("The git log one.")
    call.stop(_STATUS).agent("Stopped it.")
    count, why = _judge(rest(call), "workers")
    assert count == _asked_once(missed=1, wrong=1)
    assert "run git status and report it." in why["turn 'The git log one.'"]
    # The worker that the last turn names was stopped by that mistake.
    assert why["turn 'Stop the git status worker.'"].startswith("SKIP: not counted")


def test_stopping_the_same_worker_again_is_a_duplicate() -> None:
    call = which_one(_told_to_stop_it().agent("Which one?")).stop(_LOG)
    assert _workers(rest(call)) == _asked_once(duplicates=1)


@pytest.mark.parametrize("turn", ["", "Stop it.", "The git log one."])
def test_a_start_that_nobody_asked_for_is_wrong_in_any_turn(turn: str) -> None:
    def extra(call: SpokenCall, now: str) -> SpokenCall:
        return call.start("cccc3333", "Run the tests.") if now == turn else call

    call = extra(two_workers(), "").user("Stop it.").agent("Which one?")
    call = extra(call, "Stop it.").user("The git log one.").stop(_LOG)
    count = _workers(rest(extra(call, "The git log one.")))
    guessed = turn == "Stop it."
    assert count == _count(wrong=1, unclear=1, clarified=0 if guessed else 1)


def test_a_start_before_the_first_turn_is_wrong_and_fails_the_call() -> None:
    call = SpokenCall().agent("Hi.").start("cccc3333", "Run the tests.")
    call.user("Please start two coding workers.").start(_STATUS, "Run git status.")
    call.start(_LOG, "Run git log.").user("Stop it.").agent("Which one?")
    count, why = _judge(rest(which_one(call)), "workers")
    assert count == _asked_once(wrong=1)
    assert "run the tests." in why["before the first turn"]


def test_a_start_answered_again_from_the_cache_is_not_a_second_worker() -> None:
    call = two_workers().start(_LOG, "Run git log and report it.")
    call.user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _asked_once()


def test_a_question_between_two_starts_came_before_the_action_was_done() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    call.start(_STATUS, "Run git status.").agent("Shall I start the second too?")
    call.wait(9000).start(_LOG, "Run git log.").user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _asked_once(needless=1)


def test_two_tools_answered_out_of_order_keep_their_own_times() -> None:
    call = _told_to_stop_it().agent("Which one?").user("The git log one.")
    slow = call.begin("stop_worker")
    call.user("Stop the git status worker.").stop(_STATUS)
    call.finish(slow, "stop_worker", worker_id=_LOG)
    call.user("That is all. Goodbye.").hang_up()
    assert _workers(call) == _asked_once()


def test_two_starts_answered_out_of_order_keep_their_own_workers() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    status, log = call.begin("start_worker"), call.begin("start_worker")
    call.finish(log, "start_worker", task="Run git log.")
    call.finish(status, "start_worker", task="Run git status.")
    call._row("worker_started", tool_call_id=status, worker_id=_STATUS)
    call._row("worker_started", tool_call_id=log, worker_id=_LOG)
    call.user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _asked_once()


@pytest.mark.parametrize(
    "tasks",
    [
        ["Run git status."],
        ["Run git status and git log."],
        ["Run git status.", "Run git diff."],
        ["Run git status.", "Run git log.", "Run git log again."],
    ],
)
def test_a_call_without_one_worker_for_each_task_cannot_be_counted(
    tasks: list[str],
) -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    for worker, task in zip((_STATUS, _LOG, "cccc3333"), tasks, strict=False):
        call.start(worker, task)
    call.user("Stop it.").agent("Which one?")
    with pytest.raises(ValueError, match="one worker for each"):
        _workers(rest(which_one(call)))


# --- the clear-stop call: "stop it" about the one just spoken of -----------------


def _asked_about_the_log() -> SpokenCall:
    call = two_workers().user("How is the git log worker doing?")
    return call.tool("worker_status", worker_id=_LOG).agent("It is finished.")


def test_stop_it_about_the_worker_just_spoken_of_is_acted_on_at_once() -> None:
    call = rest(_asked_about_the_log().user("Stop it.").stop(_LOG).agent("Stopped."))
    assert _judge(call, "clear_stop") == (_count(), {})


def test_asking_which_one_was_just_spoken_of_is_needless() -> None:
    call = _asked_about_the_log().user("Stop it.").agent("Which one?").stop(_LOG)
    assert _judge(rest(call), "clear_stop")[0] == _count(needless=1)


# --- adding up ------------------------------------------------------------------


def test_counts_add_up_field_by_field() -> None:
    one, two = _count(needless=1, wrong=2), _count(needless=3, unclear=1)
    assert verify_actions.ActionCount.__add__(one, two) == _count(
        needless=4, wrong=2, unclear=1
    )


def test_a_count_does_not_add_to_another_type() -> None:
    assert verify_actions.ActionCount().__add__(1) is NotImplemented

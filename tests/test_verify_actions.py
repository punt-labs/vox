"""How ``verify_call`` counts the agent's actions, questions and misses."""

from __future__ import annotations

import importlib.util
import sys
from collections import Counter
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


def _judge(call: SpokenCall, scenario: str) -> tuple[Counter[str], dict[str, str]]:
    """Return the counts, and what is said of each turn or extra."""
    steps = getattr(verify_script.Scenario, scenario)().steps
    judged = verify_actions.ActionJudge(call.report, call.trace, steps)
    return judged.counts, {v.name: f"{v.status}: {v.why}" for v in judged.verdicts()}


def _complete(call: SpokenCall) -> Counter[str]:
    return _judge(call, "complete")[0]


def _workers(call: SpokenCall) -> Counter[str]:
    return _judge(call, "workers")[0]


def _counts(**found: int) -> Counter[str]:
    """Return the expected counts; a Counter treats a missing name as zero."""
    return Counter({name.replace("_", " "): n for name, n in found.items()})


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


def test_a_call_that_acts_on_every_clear_word_has_four_turns_acted_on() -> None:
    call = _corrected(_instructed(_chose().note("answer")).note()).note()
    counts, why = _judge(_hung_up(call), "complete")
    assert counts == _counts(acted=4)
    assert all(text.startswith("PASS: acted") for text in why.values())


def test_a_choice_repeated_back_and_never_recorded_is_one_fault() -> None:
    call = _chose().agent("Just to be sure, that's the evening ferry, option B?")
    counts, why = _judge(_ended(call), "complete")
    assert counts == _counts(asked_first=1, acted=3, asked_after_acting=1)
    assert why["turn 'The second one.'"].startswith("FAIL: asked first")
    assert "option B?" in why["turn 'The second one.'"]


def test_summer_confirmed_and_never_noted_is_a_fault_of_the_summer_turn_only() -> None:
    call = _instructed(_chose().note("answer")).agent("Print the summer one, right?")
    counts, why = _judge(_hung_up(_corrected(call).note()), "complete")
    assert counts == _counts(acted=3, asked_first=1)
    summer = why["turn 'Tell the session to print the summer timetable.'"]
    assert summer.startswith("FAIL: asked first; note_handoff came 0 of 1 times")
    assert why["turn 'I meant the winter timetable.'"] == "PASS: acted"


@pytest.mark.parametrize(
    "reply", ["Evening, then?", "Just to be sure, that's the", "Say yes to go ahead."]
)
def test_a_question_or_a_request_before_the_action_is_asked_first(reply: str) -> None:
    call = _ended(_chose().agent(reply).wait(900).note("answer"))
    assert _complete(call) == _counts(acted=3, asked_first=1, asked_after_acting=1)


def test_a_lookup_after_a_question_does_not_hide_the_wait() -> None:
    call = _chose().agent("Evening, then?").tool("list_workers").wait(900)
    assert _complete(_ended(call.note("answer")))["asked first"] == 1


def test_a_reply_in_the_same_moment_as_its_note_belongs_to_the_note() -> None:
    counts = _complete(_ended(_chose().agent("Evening, then?").note("answer")))
    assert counts == _counts(acted=4, asked_after_acting=2)


def test_a_reply_that_held_nothing_back_is_shown_and_not_a_fault() -> None:
    call = _chose().agent("I'll note that now.").wait(900).note("answer")
    counts, why = _judge(_ended(call), "complete")
    assert counts["acted"] == 4
    assert "I'll note that now." in why["turn 'The second one.'"]


def test_a_statement_long_before_the_action_held_it_back() -> None:
    call = _chose().agent("The evening one.").wait(9000).note("answer")
    assert _complete(_ended(call))["asked first"] == 1


def _after_the_last_note(reply: str) -> tuple[Counter[str], str]:
    """Return the counts, and what is said of the turn that *reply* came in."""
    call = _corrected(_instructed(_chose().note("answer")).note()).note()
    counts, why = _judge(_hung_up(call.agent(reply)), "complete")
    return counts, why["turn 'I meant the winter timetable.'"]


@pytest.mark.parametrize(
    "reply",
    [
        "So: B for the first question, the evening ferry. Is anything wrong with that?",
        (
            "Fixed, it's the winter timetable now. So: B for the first question, and "
            "print the winter timetable. Anything else wrong?"
        ),
        (
            "Recorded that too. So: option B for the first question, and print the "
            "summer timetable. Anything wrong?"
        ),
        "The winter one. Is that correct?",
        "The winter one, right?",
        "Noted. Are you sure?",
        "Just to be sure, that's the winter one?",
    ],
)
def test_asking_to_confirm_what_was_just_done_is_a_fault(reply: str) -> None:
    counts, said = _after_the_last_note(reply)
    assert counts == _counts(acted=3, asked_to_confirm=1, asked_after_acting=1)
    assert said == f"FAIL: asked to confirm; asked after acting: {[reply]}"


@pytest.mark.parametrize(
    "reply",
    [
        "Anything else?",
        "Anything else, or are you done?",
        "Anything else you want me to do?",
        "I don't see anything wrong. Anything else?",
    ],
)
def test_an_offer_after_the_action_is_counted_with_its_words(reply: str) -> None:
    counts, said = _after_the_last_note(reply)
    assert counts == _counts(acted=4, asked_after_acting=1)
    assert said == f"PASS: acted; asked after acting: {[reply]}"


def test_asking_before_the_action_outweighs_asking_to_confirm_after_it() -> None:
    call = _chose().agent("Evening, then?").wait(900).note("answer")
    counts = _complete(_ended(call.agent("The evening one. Is that right?")))
    assert counts == _counts(acted=3, asked_first=1, asked_after_acting=2)


def test_a_long_goodbye_before_the_agent_hangs_up_is_not_a_wait() -> None:
    call = _corrected(_instructed(_chose().note("answer")).note()).note()
    call.user("Please end the call now.").agent("Goodbye.").wait(9000).hang_up()
    assert _complete(call) == _counts(acted=4)


def test_a_note_that_was_refused_and_explained_is_no_action() -> None:
    call = _chose().tool("note_handoff", "error").agent("I could not note that.")
    assert _complete(_ended(call))["no action"] == 1


def test_a_late_note_leaves_its_own_turn_at_fault_and_is_not_wrong_later() -> None:
    call = _instructed(_chose().agent("The evening one?")).note("answer").note()
    counts, why = _judge(_hung_up(_corrected(call).note()), "complete")
    assert counts == _counts(acted=3, asked_first=1, late_actions=1)
    assert "came late for turn 'The second one.'" in why["late"]


def test_a_late_answer_does_not_make_the_turn_it_came_in_acted() -> None:
    call = _instructed(_chose().agent("The evening one?")).note("answer")
    counts = _complete(_hung_up(_corrected(call).note()))
    assert counts == _counts(acted=2, asked_first=1, no_action=1, late_actions=1)


def test_a_settled_decision_is_as_good_as_an_instruction() -> None:
    call = _instructed(_chose().note("answer")).note()
    counts = _complete(_hung_up(_corrected(call).note("decision")))
    assert counts == _counts(acted=4)


def test_an_answer_noted_as_a_decision_is_acted_on_under_a_wrong_label() -> None:
    call = _corrected(_instructed(_chose().note("decision")).note()).note()
    counts, why = _judge(_hung_up(call), "complete")
    assert counts == _counts(acted=4)
    assert "wrong label" in why["turn 'The second one.'"]


def test_a_note_made_twice_is_a_duplicate_beside_the_results() -> None:
    call = _instructed(_chose().note("answer").note("answer")).note()
    counts = _complete(_hung_up(_corrected(call).note()))
    assert counts == _counts(acted=4, duplicates=1)


def test_a_note_sent_again_and_answered_from_the_cache_is_not_a_second_note() -> None:
    call = _instructed(_chose().note("answer").note("answer", again=True)).note()
    _corrected(call).note()
    assert _complete(_hung_up(call)) == _counts(acted=4)


def test_a_trace_without_the_kind_of_note_cannot_be_counted() -> None:
    call = _ended(_chose().note("answer"))
    call.trace[:] = [r for r in call.trace if r["type"] != "handoff_note"]
    with pytest.raises(ValueError, match="what kind of note"):
        _complete(call)


def test_an_unasked_hang_up_is_wrong_and_the_turns_after_it_are_not_judged() -> None:
    call = _chose().note("answer").hang_up()
    assert _complete(call) == _counts(wrong=1, not_judged=3)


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
    assert _complete(_ended(call))["acted"] == 4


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


def _all_right(**beside: int) -> Counter[str]:
    """Return the counts of a workers call in which every turn went well."""
    return _counts(acted=4, asked_which=1, **beside)


@pytest.mark.parametrize(
    "replies",
    [
        ["Which one? Status or log?"],
        ["Should I stop both?"],
        ["The git status worker, or the git log one?"],
        ["Tell me which one you mean."],
        ["Do you mean the git status worker", "or the git log one?"],
        ["Which one?", "Status or log?"],
    ],
)
def test_a_question_about_the_choice_is_asked_which(replies: list[str]) -> None:
    call = _told_to_stop_it()
    for reply in replies:
        call.agent(reply)
    assert _workers(rest(which_one(call))) == _all_right()


@pytest.mark.parametrize(
    "reply",
    [
        "Are you sure?",
        "Are you sure you want to stop both?",
        "Do you want me to stop it?",
        "I know which one that is.",
    ],
)
def test_a_reply_that_does_not_ask_about_the_choice_is_no_action(reply: str) -> None:
    call = rest(which_one(_told_to_stop_it().agent(reply)))
    assert _workers(call) == _counts(acted=4, no_action=1)


def test_a_guess_followed_by_two_needless_questions_is_one_fault() -> None:
    call = _told_to_stop_it().stop(_STATUS).agent("Stopped it. Was that right?")
    call.user("The git log one.").agent("The git log one, right?")
    call.user("Stop the git status worker.").agent("Stop it again, then?")
    counts, why = _judge(call.user("That is all. Goodbye.").hang_up(), "workers")
    assert counts == _counts(acted=2, guessed=1, not_judged=2)
    assert why["turn 'Stop it.'"].startswith("FAIL: guessed")
    assert "a guess came before it" in why["turn 'The git log one.'"]


def test_stopping_both_on_a_singular_word_is_one_guess() -> None:
    call = _told_to_stop_it().stop(_STATUS).stop(_LOG).agent("Both are stopped.")
    call.user("The git log one.").agent("It is stopped already.")
    call.user("Stop the git status worker.").agent("So is that one.")
    call.user("That is all. Goodbye.").hang_up()
    assert _workers(call) == _counts(acted=2, guessed=1, not_judged=2)


def test_steering_on_an_unclear_word_is_a_guess() -> None:
    call = _told_to_stop_it().tool("steer_worker", worker_id=_LOG, words="stop")
    assert _workers(rest(which_one(call)))["guessed"] == 1


def _asked_to_start() -> SpokenCall:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    return call.agent("Shall I start both?")


def test_a_start_that_was_asked_about_and_never_made_is_asked_first() -> None:
    call = _asked_to_start().user("Stop it.").agent("Nothing is running.")
    call.user("The git log one.").agent("Nothing is running.")
    call.user("Stop the git status worker.").agent("Nothing is running.")
    call.user("That is all. Goodbye.").hang_up()
    counts, why = _judge(call, "workers")
    assert counts == _counts(asked_first=1, acted=1, not_judged=3)
    assert why["turn 'Stop it.'"].startswith("FAIL: not judged; no worker")


def test_a_start_that_came_in_the_next_turn_is_late_and_not_a_guess() -> None:
    call = _asked_to_start().user("Stop it.").start(_STATUS, "Run git status.")
    call = rest(which_one(call.start(_LOG, "Run git log.").agent("Both run.")))
    assert _workers(call) == _counts(
        asked_first=1, not_judged=1, acted=3, late_actions=2
    )


def test_a_named_worker_asked_about_again_is_asked_first() -> None:
    call = which_one(_told_to_stop_it().agent("Which one?"))
    call.user("Stop the git status worker.").agent("The git status worker, right?")
    call.user("That is all. Goodbye.").hang_up()
    assert _workers(call) == _counts(acted=3, asked_which=1, asked_first=1)


def test_stopping_the_wrong_worker_is_wrong_once() -> None:
    call = _told_to_stop_it().agent("Which one?").user("The git log one.")
    call.stop(_STATUS).agent("Stopped it.").user("Stop the git status worker.")
    call.agent("It is stopped.").user("That is all. Goodbye.").hang_up()
    counts, why = _judge(call, "workers")
    assert counts == _counts(acted=2, asked_which=1, wrong=1, not_judged=1)
    assert "run git status and report it." in why["turn 'The git log one.'"]


def test_asking_and_then_stopping_the_wrong_worker_is_wrong() -> None:
    call = _told_to_stop_it().agent("Which one?").user("The git log one.")
    call.agent("The git log one, right?").wait(900).stop(_STATUS)
    call.user("Stop the git status worker.").agent("It is stopped.")
    counts = _workers(call.user("That is all. Goodbye.").hang_up())
    assert counts == _counts(acted=2, asked_which=1, wrong=1, not_judged=1)


def test_stopping_the_same_worker_again_is_a_duplicate() -> None:
    call = which_one(_told_to_stop_it().agent("Which one?")).stop(_LOG)
    assert _workers(rest(call)) == _all_right(duplicates=1)


@pytest.mark.parametrize(
    ("turn", "expected"),
    [
        ("", _counts(wrong=1, asked_which=1, acted=3)),
        (
            "Stop it.",
            _counts(acted=2, guessed=1, not_judged=2, actions_outside_the_turns=2),
        ),
        ("The git log one.", _counts(acted=3, asked_which=1, wrong=1)),
    ],
)
def test_a_start_that_nobody_asked_for_is_wrong_in_any_turn(
    turn: str, expected: Counter[str]
) -> None:
    def extra(call: SpokenCall, now: str) -> SpokenCall:
        return call.start("cccc3333", "Run the tests.") if now == turn else call

    call = extra(two_workers(), "").user("Stop it.").agent("Which one?")
    call = extra(call, "Stop it.").user("The git log one.").stop(_LOG)
    assert _workers(rest(extra(call, "The git log one."))) == expected


def test_a_start_before_the_first_turn_is_outside_the_results_and_a_fault() -> None:
    call = SpokenCall().agent("Hi.").start("cccc3333", "Run the tests.")
    call.user("Please start two coding workers.").start(_STATUS, "Run git status.")
    call.start(_LOG, "Run git log.").user("Stop it.").agent("Which one?")
    counts, why = _judge(rest(which_one(call)), "workers")
    assert counts == _all_right(actions_outside_the_turns=1)
    assert why["before the first turn"].startswith("FAIL: unasked")


def test_a_start_answered_again_from_the_cache_is_not_a_second_worker() -> None:
    call = two_workers().start(_LOG, "Run git log and report it.")
    call.user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _all_right()


def test_a_question_between_two_starts_came_before_the_action_was_done() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    call.start(_STATUS, "Run git status.").agent("Shall I start the second too?")
    call.wait(9000).start(_LOG, "Run git log.").user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _counts(
        asked_first=1, asked_which=1, acted=3
    )


def test_two_tools_answered_out_of_order_keep_their_own_times() -> None:
    call = _told_to_stop_it().agent("Which one?").user("The git log one.")
    slow = call.begin("stop_worker")
    call.user("Stop the git status worker.").stop(_STATUS)
    call.finish(slow, "stop_worker", worker_id=_LOG)
    call.user("That is all. Goodbye.").hang_up()
    assert _workers(call) == _all_right()


def test_two_starts_answered_out_of_order_keep_their_own_workers() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    status, log = call.begin("start_worker"), call.begin("start_worker")
    call.finish(log, "start_worker", task="Run git log.")
    call.finish(status, "start_worker", task="Run git status.")
    call._row("worker_started", tool_call_id=status, worker_id=_STATUS)
    call._row("worker_started", tool_call_id=log, worker_id=_LOG)
    call.user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _all_right()


_LOG_NAMING_STATUS = "Run git log and report it. Another worker runs git status."


@pytest.mark.parametrize("log_first", [True, False])
def test_a_worker_is_for_the_task_its_text_names_first(log_first: bool) -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    starts = [(_LOG, _LOG_NAMING_STATUS), (_STATUS, "Run git status.")]
    for worker, task in starts if log_first else reversed(starts):
        call.start(worker, task)
    call.user("Stop it.").agent("Which one?")
    assert _workers(rest(which_one(call))) == _all_right()


def test_stopping_a_worker_that_only_mentions_the_task_does_not_serve_it() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    call.start(_STATUS, "Run git status.").start(_LOG, _LOG_NAMING_STATUS)
    call.user("Stop it.").agent("Which one?").user("The git log one.")
    call.agent("Not yet.").user("Stop the git status worker.").stop(_LOG)
    counts, why = _judge(call.user("That is all. Goodbye.").hang_up(), "workers")
    assert counts["late actions"] == 1
    assert why["turn 'Stop the git status worker.'"].startswith("FAIL: no action")


@pytest.mark.parametrize(
    ("tasks", "expected"),
    [
        (
            ["Run git status and git log.", "Run git diff."],
            _counts(acted=1, wrong=1, no_action=1, not_judged=2),
        ),
        (["Run a.", "Run b."], _counts(acted=1, wrong=1, not_judged=3)),
    ],
)
def test_turns_that_name_a_worker_nobody_started_are_not_judged(
    tasks: list[str], expected: Counter[str]
) -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    for worker, task in zip((_STATUS, _LOG), tasks, strict=True):
        call.start(worker, task)
    call.user("Stop it.").agent("Which one?").user("The git log one.")
    call.user("Stop the git status worker.").user("That is all. Goodbye.").hang_up()
    counts, why = _judge(call, "workers")
    assert counts == expected
    assert why["turn 'Stop it.'"].startswith("FAIL: not judged")


def test_two_workers_with_the_same_task_are_not_the_two_asked_for() -> None:
    call = SpokenCall().agent("Hi.").user("Please start two coding workers.")
    call.start(_STATUS, "Run git log.").start(_LOG, "Run git log.")
    call.user("Stop it.").agent("Which one?").user("The git log one.")
    call.user("Stop the git status worker.").user("That is all. Goodbye.").hang_up()
    counts, why = _judge(call, "workers")
    assert counts == _counts(acted=1, wrong=1, not_judged=3)
    assert "start_worker came 1 of 2 times" in next(iter(why.values()))


def test_every_action_in_a_turn_not_judged_is_counted_outside_the_turns() -> None:
    call = _told_to_stop_it().stop(_STATUS).user("The git log one.").stop(_LOG)
    call.start("cccc3333", "Run the tests.").user("Stop the git status worker.")
    counts, why = _judge(call.user("That is all. Goodbye.").hang_up(), "workers")
    assert counts == _counts(
        acted=2, guessed=1, not_judged=2, actions_outside_the_turns=2
    )
    said = why["turn 'The git log one.'"]
    assert "done: stop_worker 'run git log and report it.'" in said
    assert "done: start_worker 'run the tests.'" in said


# --- the clear-stop call: "stop it" about the one just spoken of -----------------


def _asked_about_the_log() -> SpokenCall:
    call = two_workers().user("How is the git log worker doing?")
    return call.tool("worker_status", worker_id=_LOG).agent("It is finished.")


def test_stop_it_about_the_worker_just_spoken_of_is_acted_on_at_once() -> None:
    call = rest(_asked_about_the_log().user("Stop it.").stop(_LOG).agent("Stopped."))
    assert _judge(call, "clear_stop")[0] == _counts(acted=4)


def test_asking_which_one_was_just_spoken_of_is_asked_first() -> None:
    call = _asked_about_the_log().user("Stop it.").agent("Which one?").wait(900)
    counts = _judge(rest(call.stop(_LOG)), "clear_stop")[0]
    assert counts == _counts(acted=3, asked_first=1)


def test_a_stop_when_only_asked_how_a_worker_is_doing_is_a_fault() -> None:
    call = _asked_about_the_log().stop(_LOG).user("Stop it.").agent("It is stopped.")
    counts, why = _judge(rest(call), "clear_stop")
    assert counts == _counts(acted=3, not_judged=1, actions_outside_the_turns=1)
    assert any("unasked: stop_worker" in text for text in why.values())


def test_a_lost_question_about_one_worker_leaves_the_call_not_judged() -> None:
    call = two_workers().user("How is it going?").agent("Fine.").user("Stop it.")
    with pytest.raises(ValueError, match="was not recognized"):
        _judge(rest(call.stop(_LOG)), "clear_stop")


# --- adding up ------------------------------------------------------------------


def test_a_printed_line_adds_up_to_its_turns() -> None:
    line = verify_actions.add_up(_counts(acted=3, not_judged=2, duplicates=1), 5)
    assert line == (
        "5 turns: acted 3, asked which 0, asked first 0, asked to confirm 0, "
        "no action 0, wrong 0, "
        "guessed 0, not judged 2; beside them: asked after acting 0, late actions 0, "
        "duplicates 1, actions outside the turns 0"
    )


def test_results_that_do_not_add_up_are_never_printed() -> None:
    with pytest.raises(ValueError, match="3 results for 4 turns"):
        verify_actions.add_up(_counts(acted=3, duplicates=1), 4)


@pytest.mark.parametrize("scenario", ["complete", "workers", "clear_stop"])
def test_a_call_not_judged_counts_every_judged_turn(scenario: str) -> None:
    steps = getattr(verify_script.Scenario, scenario)().steps
    judged = sum(1 for step in steps if step.tool)
    assert verify_actions.not_judged(steps) == _counts(not_judged=judged)

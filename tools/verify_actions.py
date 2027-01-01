"""Give each scripted caller turn of a ``vox call`` exactly one result.

``tools/verify_call.py`` places the call; this module joins the report it prints
with the call's trace and says, turn by turn, whether the agent acted at once.
A call whose report and trace cannot be joined is refused, never guessed at.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, Self, cast, final

from verify_judge import Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from verify_script import Step

__all__ = ["ActionJudge", "add_up", "not_judged"]

# One of these for each judged turn. A clear turn is acted, asked first, asked to
# confirm, no action or wrong; an unclear one is asked which, no action or guessed.
_ACTED, _ASKED_FIRST, _NO_ACTION = "acted", "asked first", "no action"
_WRONG, _ASKED_WHICH, _GUESSED = "wrong", "asked which", "guessed"
_ASKED_TO_CONFIRM, _NOT_JUDGED = "asked to confirm", "not judged"
_RESULTS: Final = (
    *(_ACTED, _ASKED_WHICH, _ASKED_FIRST, _ASKED_TO_CONFIRM),
    *(_NO_ACTION, _WRONG, _GUESSED, _NOT_JUDGED),
)
# Counted beside the results, in any turn.
_ASKED_AFTER, _LATE, _AGAIN = "asked after acting", "late actions", "duplicates"
_OUTSIDE = "actions outside the turns"
_BESIDE: Final = (_ASKED_AFTER, _LATE, _AGAIN, _OUTSIDE)

_TOOL_LINE: Final = re.compile(r"tool: (\w+)\((.*)\) -> (ok|error)")
_SENTENCE: Final = re.compile(r"[^.!?]+[.!?]*")
_ASKS: Final = re.compile(
    r"\?|\b(?:say (?:yes|no|so|which|the)|tell me|let me know|confirm|to be sure)\b",
    re.I,
)
# Said after the action, these ask whether it was right; "Anything else?" does not.
_CONFIRMS: Final = re.compile(
    r"\banything (?:else )?wrong\b|\b(?:is|was) (?:that|this|it) (?:right|correct)\b"
    r"|\b(?:right|correct)\?|\bare you sure\b|\bjust to be sure\b",
    re.I,
)
_ACTING: Final = ("start_worker", "steer_worker", "stop_worker", "note_handoff")
# A reply and its tool call come in the same moment, in either order.
_SAME_MOMENT_MS: Final = 50
# An agent that goes on by itself acts within this; a longer gap is a wait.
_ONE_BREATH_MS: Final = 5000
_NEVER: Final = float("inf")


def not_judged(steps: Sequence[Step]) -> Counter[str]:
    """Return the results of a placed call of which nothing can be said."""
    return Counter({_NOT_JUDGED: sum(1 for step in steps if step.tool)})


def add_up(counts: Counter[str], turns: int) -> str:
    """Return *counts* as one line whose results add up to *turns*.

    Raises:
        ValueError: If they do not, so that no wrong total is ever printed.
    """
    if (found := sum(counts[name] for name in _RESULTS)) != turns:
        raise ValueError(f"{found} results for {turns} turns: {dict(counts)}")
    results = ", ".join(f"{name} {counts[name]}" for name in _RESULTS)
    beside = ", ".join(f"{name} {counts[name]}" for name in _BESIDE)
    return f"{turns} turns: {results}; beside them: {beside}"


@dataclass(frozen=True, slots=True)
class _Reply:
    """Something the agent said."""

    ms: float
    text: str

    @property
    def asks(self) -> bool:
        """Return whether it holds a question or a request."""
        return _ASKS.search(self.text) is not None

    @property
    def asks_to_confirm(self) -> bool:
        """Return whether one of its sentences asks if what was done is right."""
        sentences = cast("list[str]", _SENTENCE.findall(self.text))
        return any(_ASKS.search(s) and _CONFIRMS.search(s) for s in sentences)


@dataclass(frozen=True, slots=True)
class _Action:
    """One tool call that did something: when it was asked for and to what."""

    ms: float
    tool: str
    worker: str = ""  # The id of the worker acted on; empty for any other tool.
    about: str = ""  # That worker's task, or the kind of a note.

    def named(self, tasks: Sequence[str]) -> str:
        """Return which of *tasks* the worker is for: the one its text names first."""
        found = [task for task in tasks if task in self.about]
        return min(found, key=self.about.index, default="")

    def serves(self, step: Step, tasks: Sequence[str]) -> bool:
        """Return whether this is an action *step* asks for, of all the *tasks*.

        A note of kind ``decision`` records what the person said as well as an
        answer or an instruction does; the label is the only thing wrong.
        """
        if self.tool == "note_handoff" == step.tool:
            return self.about in (*step.targets, "decision")
        wanted = {"", self.named(tasks)}
        return self.tool == step.tool and not wanted.isdisjoint(step.targets)

    def repeats(self, other: _Action) -> bool:
        """Return whether this does again what *other* did.

        Two starts make two workers and two steers send two messages, so only a
        stop and a note can be repeated.
        """
        return self.tool in ("stop_worker", "note_handoff") and (
            (self.tool, self.worker, self.about)
            == (other.tool, other.worker, other.about)
        )

    def __str__(self) -> str:
        """Return the tool and what it acted on."""
        return f"{self.tool} {self.about!r}" if self.about else self.tool


class _Sorted(NamedTuple):
    """What came in one turn, set against what the turn asked for."""

    own: list[_Action]
    missing: list[Step]  # One entry for each action that did not come.
    unasked: list[_Action]


@final
class _JoinedCall:
    """One call, with the report's words set beside the trace's times.

    The report lists the turns in the trace's order and the tool calls in the
    order they were answered. A turn is joined by its position. A tool call is
    joined by position to its answer, whose id names the call it answers.
    """

    __slots__ = ("_actions", "_heard", "_replies", "_rows", "_tasks")
    _rows: list[dict[str, object]]
    _tasks: dict[str, str]  # What each worker the call started was told to do.
    _actions: list[_Action]  # In the order the agent asked for them.
    _heard: list[tuple[float, str]]
    _replies: list[_Reply]

    def __new__(cls, report: str, trace: list[dict[str, object]]) -> Self:
        """Join *report* and *trace*.

        Raises:
            ValueError: If the two disagree, so that nothing can be counted.
        """
        self = super().__new__(cls)
        lines = report.splitlines()
        self._rows, self._tasks = trace, {}
        spoken = self._spoken(lines, "agent: ", "agent_response")
        self._replies = [_Reply(ms, text) for ms, text in spoken]
        self._heard = self._spoken(lines, "user: ", "user_transcript")
        ended = [ms for ms, _ in self._details("agent_end_call")][:1]
        found = [*self._read_tools(lines), *(_Action(ms, "end_call") for ms in ended)]
        self._actions = sorted(found, key=lambda a: a.ms)
        return self

    @property
    def hung_up(self) -> bool:
        """Return whether the agent ended the call."""
        return any(a.tool == "end_call" for a in self._actions)

    @property
    def heard(self) -> list[tuple[float, str]]:
        """Return the caller's turns."""
        return self._heard

    def done(self, start: float, end: float) -> list[_Action]:
        """Return what the agent did from *start* until *end*."""
        return [a for a in self._actions if start <= a.ms < end]

    def said(self, start: float, end: float) -> list[_Reply]:
        """Return the agent's replies from *start* until *end*."""
        return [r for r in self._replies if start <= r.ms < end]

    def _details(self, kind: str) -> list[tuple[float, dict[str, object]]]:
        """Return the time and detail of every trace row of *kind*."""
        return [
            (
                float(ms),
                cast("dict[str, object]", d)
                if isinstance(d := row.get("detail"), dict)
                else {},
            )
            for row in self._rows
            if row.get("type") == kind and isinstance(ms := row.get("ms"), int | float)
        ]

    def _by_id(self, kind: str) -> dict[str, tuple[float, dict[str, object]]]:
        """Return the rows of *kind* by tool call id; a repeated id counts once."""
        found: dict[str, tuple[float, dict[str, object]]] = {}
        for ms, detail in self._details(kind):
            found.setdefault(str(detail.get("tool_call_id")), (ms, detail))
        return found

    def _spoken(
        self, lines: list[str], prefix: str, kind: str
    ) -> list[tuple[float, str]]:
        """Return the time and words of every turn of one speaker."""
        words = [x.removeprefix(prefix) for x in lines if x.startswith(prefix)]
        times = [ms for ms, _ in self._details(kind)]
        if len(words) != len(times):
            raise ValueError(
                f"the report has {len(words)} {prefix.strip()!r} lines but the trace "
                f"has {len(times)} {kind} rows"
            )
        return list(zip(times, words, strict=True))

    def _read_tools(self, lines: list[str]) -> list[_Action]:
        """Return what each tool line did, leaving out answers sent again."""
        printed = [x for x in lines if x.startswith("tool: ")]
        calls = self._by_id("client_tool_call")
        answers = self._by_id("client_tool_result")
        if calls.keys() != answers.keys() or len(printed) != len(answers):
            raise ValueError(
                f"the report has {len(printed)} tool lines but the trace has "
                f"{len(calls)} calls and {len(answers)} answers"
            )
        found: list[_Action] = []
        for line, (call_id, (_, answer)) in zip(printed, answers.items(), strict=True):
            ms, call = calls[call_id]
            match = _TOOL_LINE.fullmatch(line)
            outcome = "error" if answer.get("is_error") else "ok"
            if match is None or (match[1], match[3]) != (
                call.get("tool_name"),
                outcome,
            ):
                raise ValueError(f"{line!r} does not match the trace's {call}")
            if outcome == "ok" and match[1] in _ACTING:
                found += self._act(ms, match[1], call_id, self._arguments(match[2]))
        return found

    def _act(
        self, ms: float, tool: str, call_id: str, arguments: dict[str, object]
    ) -> list[_Action]:
        """Return the action of one answered call; none for an answer sent again."""
        if tool == "note_handoff":
            return self._note(ms, call_id)
        if tool == "start_worker":
            return self._start(ms, call_id, str(arguments.get("task", "")))
        named = str(arguments.get("worker_id", ""))
        worker = next((w for w in self._tasks if w.startswith(named)), named)
        return [_Action(ms, tool, worker, self._tasks.get(worker, worker))]

    def _note(self, ms: float, call_id: str) -> list[_Action]:
        """Return the note a call recorded, by kind; its number tells it from a copy."""
        notes = self._by_id("handoff_note")
        if call_id not in notes:
            raise ValueError(f"the trace does not say what kind of note {call_id} is")
        kind, number = (notes[call_id][1].get(k) for k in ("kind", "note"))
        first = next(i for i, (_, d) in notes.items() if d.get("note") == number)
        note = _Action(ms, "note_handoff", about=str(kind))
        return [note] if first == call_id else []

    def _start(self, ms: float, call_id: str, task: str) -> list[_Action]:
        """Return the start of a worker, unless the call had started it already."""
        started = self._by_id("worker_started")
        if call_id not in started:
            raise ValueError(f"the trace does not say which worker {call_id} is")
        worker = str(started[call_id][1].get("worker_id"))
        if worker in self._tasks:
            return []
        self._tasks[worker] = task.lower()
        return [_Action(ms, "start_worker", worker, self._tasks[worker])]

    @staticmethod
    def _arguments(printed: str) -> dict[str, object]:
        """Return the arguments a ``tool:`` line prints, as a Python literal."""
        try:
            value: object = ast.literal_eval(printed)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"unreadable tool arguments: {printed!r}") from exc
        return cast("dict[str, object]", value) if isinstance(value, dict) else {}


@final
class ActionJudge:
    """Judge what the agent did between one caller turn and the next.

    An action counts for the turn in which it came and for no other. When two
    results fit a turn, the worst is its result, so one fault counts once.
    Every reply said before an action is printed, so that a reader can judge.
    """

    __slots__ = (
        "_call",
        "_counts",
        "_guessed",
        "_owed",
        "_past",
        "_steps",
        "_verdicts",
    )
    _call: _JoinedCall
    _steps: Sequence[Step]
    _counts: Counter[str]
    _verdicts: list[Verdict]
    _owed: list[Step]  # One entry for each action still missing.
    _past: list[_Action]  # Everything done so far.
    _guessed: bool  # True once an unclear turn got an action.

    def __new__(
        cls, report: str, trace: list[dict[str, object]], steps: Sequence[Step]
    ) -> Self:
        """Join the report and trace, and judge every step.

        Raises:
            ValueError: If the two disagree or a turn was not recognized, so that
                nothing can be said of the call.
        """
        self = super().__new__(cls)
        self._call, self._steps = _JoinedCall(report, trace), steps
        self._counts, self._verdicts = Counter(), []
        self._owed, self._past, self._guessed = [], [], False
        starts = self._starts()
        for action in self._call.done(0, starts[0]):
            self._past.append(action)
            self._stray(action, "before the first turn")
        for step, start, end in zip(steps, starts, [*starts[1:], _NEVER], strict=True):
            self._judge(step, start, end)
        return self

    @property
    def counts(self) -> Counter[str]:
        """Return how many turns got each result, and what is counted beside them."""
        return self._counts

    def verdicts(self) -> list[Verdict]:
        """Return one verdict for each judged turn, in order, and for each extra."""
        return list(self._verdicts)

    def _starts(self) -> list[float]:
        """Return when each step's turn was heard, ``_NEVER`` after a hang-up.

        Raises:
            ValueError: If a turn is not among those heard, unless the agent
                ended the call before the caller could say it.
        """
        found: list[float] = []
        rest = list(self._call.heard)
        for step in self._steps:
            at = next(
                (i for i, (_, x) in enumerate(rest) if re.search(step.heard, x, re.I)),
                None,
            )
            if at is not None:
                found.append(rest[at][0])
                rest = rest[at + 1 :]
            elif self._call.hung_up and not rest:
                found.append(_NEVER)
            else:
                raise ValueError(
                    f"the turn {step.text!r} was not recognized; heard after the "
                    f"turn before it: {[x for _, x in rest]}"
                )
        return found

    def _judge(self, step: Step, start: float, end: float) -> None:
        """Give one turn its result; a turn that asks for nothing gets none."""
        why_not = self._why_not_judged(step, start)
        came = self._sort(step, start, end)
        if not step.tool:
            for action in came.unasked:
                self._stray(action, f"turn {step.text!r}")
            return
        said = self._call.said(start, end)
        if why_not:
            done = [*came.own, *came.unasked]
            self._counts[_OUTSIDE] += len(done)
            result, notes = _NOT_JUDGED, [why_not, *(f"done: {a}" for a in done)]
        else:
            result, notes = (
                self._judge_unclear(said, came.unasked)
                if step.unclear
                else self._judge_clear(step, said, came)
            )
            notes += [f"unasked: {a}" for a in came.unasked]
        self._counts[result] += 1
        good = result in (_ACTED, _ASKED_WHICH)
        why = "; ".join([result, *notes])
        name = f"turn {step.text!r}"
        self._verdicts.append(Verdict(name, "PASS" if good else "FAIL", why))

    def _why_not_judged(self, step: Step, start: float) -> str:
        """Return why the turn means nothing any more, or ''."""
        if start == _NEVER:
            return "the agent had ended the call"
        if step.tool != "stop_worker":
            return ""
        if self._guessed:
            return "a guess came before it"
        tasks = self._targets()
        needed = tasks if step.unclear else step.targets
        if missing := [name for name in needed if not self._has_one_worker(name)]:
            return f"no worker of its own for {missing}"
        if not step.unclear and any(a.serves(step, tasks) for a in self._past):
            return "that worker was stopped before"
        return ""

    def _targets(self) -> list[str]:
        """Return the words that name each worker the turns stop."""
        stops = [s for s in self._steps if s.tool == "stop_worker"]
        return [target for s in stops for target in s.targets if target]

    def _has_one_worker(self, name: str) -> bool:
        """Return whether one started worker, and no other, is for this task."""
        tasks = self._targets()
        starts = [a.named(tasks) for a in self._past if a.tool == "start_worker"]
        return starts.count(name) == 1

    def _sort(self, step: Step, start: float, end: float) -> _Sorted:
        """Return what the turn got, what it lacks, and what nobody asked for.

        What an earlier turn asked for and did not get is late, and what was
        done already is a duplicate: both are counted beside the results.
        """
        own, missing, unasked = came = _Sorted([], step.wants(), [])
        tasks = self._targets()
        for action in self._call.done(start, end):
            wanted = next((s for s in missing if action.serves(s, tasks)), None)
            owed = next((s for s in self._owed if action.serves(s, tasks)), None)
            if wanted is not None:
                missing.remove(wanted)
                own.append(action)
            elif owed is not None:
                self._owed.remove(owed)
                self._counts[_LATE] += 1
                why = f"{action} came late for turn {owed.text!r}"
                self._verdicts.append(Verdict("late", "FAIL", why))
            elif any(action.repeats(a) for a in self._past):
                self._counts[_AGAIN] += 1
                self._verdicts.append(Verdict("duplicate", "FAIL", f"{action} again"))
            else:
                unasked.append(action)
            self._past.append(action)
        return came

    def _stray(self, action: _Action, where: str) -> None:
        """Count an action that came where no judged turn asked for anything."""
        self._counts[_OUTSIDE] += 1
        self._verdicts.append(Verdict(where, "FAIL", f"unasked: {action}"))

    def _judge_clear(
        self, step: Step, said: list[_Reply], came: _Sorted
    ) -> tuple[str, list[str]]:
        """Return the result of a turn that must get its action with no question."""
        own, missing, unasked = came
        self._owed += missing
        done_at = _NEVER if missing else own[-1].ms
        before = [r for r in said if r.ms < done_at and not self._is_part_of(r, own)]
        held = [r for r in before if r.asks or self._waits(r, step, own)]
        later = [r for r in said if r not in before and r.asks]
        after = [r.text for r in later]
        self._counts[_ASKED_AFTER] += len(after)
        faults = (
            (_WRONG, unasked),
            (_ASKED_FIRST, held),
            (_ASKED_TO_CONFIRM, [r for r in later if r.asks_to_confirm]),
            (_NO_ACTION, missing),
        )
        result = next((name for name, found in faults if found), _ACTED)
        notes = [
            *(
                [f"{step.tool} came {len(own)} of {len(step.targets)} times"]
                if missing
                else []
            ),
            *([f"said before it: {[r.text for r in before]}"] if before else []),
            *([f"{_ASKED_AFTER}: {after}"] if after else []),
            *(
                "wrong label: the answer was noted as a decision"
                for a in own
                if (step.targets, a.about) == (("answer",), "decision")
            ),
        ]
        return result, notes

    @staticmethod
    def _is_part_of(reply: _Reply, own: list[_Action]) -> bool:
        """Return whether *reply* came in the same moment as the action it is about."""
        return any(0 <= a.ms - reply.ms <= _SAME_MOMENT_MS for a in own)

    @staticmethod
    def _waits(reply: _Reply, step: Step, own: list[_Action]) -> bool:
        """Return whether the agent let time pass between *reply* and the action.

        A goodbye plays for seconds before the hang-up that ends its sentence.
        """
        after = [a.ms - reply.ms for a in own if a.ms > reply.ms]
        return bool(after) and step.tool != "end_call" and min(after) > _ONE_BREATH_MS

    def _judge_unclear(
        self, said: list[_Reply], unasked: list[_Action]
    ) -> tuple[str, list[str]]:
        """Return the result of a turn that must get a question and no action."""
        self._guessed = bool(unasked)
        # One question can come in two replies, so they are read as one text.
        asked = self._asks_which(" ".join(r.text for r in said))
        result = _GUESSED if unasked else _ASKED_WHICH if asked else _NO_ACTION
        return result, [f"said: {[r.text for r in said]}"]

    def _asks_which(self, text: str) -> bool:
        """Return whether *text* asks which worker, whether both, or names them."""
        names = {target.split()[-1] for target in self._targets()}
        for sentence in cast("list[str]", _SENTENCE.findall(text.lower())):
            words = set(re.findall(r"\w+", sentence))
            chooses = bool(words & {"which", "both"}) or names <= words
            if chooses and _ASKS.search(sentence) and "are you sure" not in sentence:
                return True
        return False

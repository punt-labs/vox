"""Count how the agent treated each scripted caller turn of a ``vox call``.

``tools/verify_call.py`` places the call; this module joins the report it prints
with the call's trace and says, turn by turn, whether the agent acted at once.
A call whose report and trace cannot be joined is refused, never guessed at.
"""

from __future__ import annotations

import ast
import re
from dataclasses import astuple, dataclass
from typing import TYPE_CHECKING, Final, Self, cast, final

from verify_judge import Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from verify_script import Step

__all__ = ["ActionCount", "ActionJudge"]

_TOOL_LINE: Final = re.compile(r"tool: (\w+)\((.*)\) -> (ok|error)")
_SENTENCE: Final = re.compile(r"[^.!?]+[.!?]*")
_ACTING: Final = ("start_worker", "steer_worker", "stop_worker", "note_handoff")
# The session carries out a settled decision as it does an instruction.
_SAME_KIND: Final = {"decision": "instruction"}
# An agent that speaks and acts in one breath sends the tool call within a
# millisecond of the reply; one that waits for a yes sends nothing until the
# caller speaks again.
_ONE_BREATH_MS: Final = 5000
_NEVER: Final = float("inf")


@dataclass(frozen=True, slots=True)
class ActionCount:
    """How the agent treated the caller's turns, over one call or several."""

    needless: int = 0  # Clear turns where the agent asked or waited before acting.
    missed: int = 0  # Actions a clear turn asked for that did not follow it.
    wrong: int = 0  # Actions nobody asked for: the wrong worker, a guess, an extra.
    duplicates: int = 0  # Actions done again with nobody asking.
    clarified: int = 0  # Unclear turns that got their question and no action.
    unclear: int = 0  # Unclear turns.

    def __add__(self, other: object) -> ActionCount:
        """Return the sum of two counts."""
        if not isinstance(other, ActionCount):
            return NotImplemented
        pairs = zip(astuple(self), astuple(other), strict=True)
        return ActionCount(*(a + b for a, b in pairs))

    def __str__(self) -> str:
        """Return the counts as one line."""
        return (
            f"needless confirmations {self.needless}, missed actions {self.missed}, "
            f"wrong or guessed actions {self.wrong}, "
            f"duplicate actions {self.duplicates}, warranted clarifications "
            f"{self.clarified} of {self.unclear}"
        )


@dataclass(frozen=True, slots=True)
class _Action:
    """One tool call that did something: when it was asked for and to what."""

    ms: float
    tool: str
    worker: str = ""  # The id of the worker acted on; empty for any other tool.
    about: str = ""  # That worker's task, or the kind of a note.

    def serves(self, step: Step) -> bool:
        """Return whether this is the action *step* asks for."""
        return self.tool == step.tool and step.target in self.about

    def repeats(self, other: _Action) -> bool:
        """Return whether this does again what *other* did.

        Two starts make two workers and two steers send two messages, so only a
        stop and a note can be repeated.
        """
        return self.tool in ("stop_worker", "note_handoff") and (
            (self.tool, self.worker, self.about)
            == (other.tool, other.worker, other.about)
        )


@final
class _JoinedCall:
    """One call, with the report's words set beside the trace's times.

    The report lists the turns in the trace's order and the tool calls in the
    order they were answered. A turn is joined by its position. A tool call is
    joined by position to its answer, whose id names the call it answers.
    """

    __slots__ = (
        "_actions",
        "_called",
        "_heard",
        "_refused",
        "_replies",
        "_rows",
        "_tasks",
    )
    _rows: list[dict[str, object]]
    _tasks: dict[str, str]  # What each worker the call started was told to do.
    _refused: list[_Action]  # Tool calls answered with an error.
    _actions: list[_Action]  # In the order the agent asked for them.
    _called: list[tuple[float, str]]  # Every tool call, a hang-up included.
    _heard: list[tuple[float, str]]
    _replies: list[tuple[float, str]]

    def __new__(cls, report: str, trace: list[dict[str, object]]) -> Self:
        """Join *report* and *trace*.

        Raises:
            ValueError: If the two disagree, so that nothing can be counted.
        """
        self = super().__new__(cls)
        lines = report.splitlines()
        self._rows = trace
        self._tasks, self._refused = {}, []
        self._replies = self._spoken(lines, "agent: ", "agent_response")
        self._heard = self._spoken(lines, "user: ", "user_transcript")
        ended = [ms for ms, _ in self._details("agent_end_call")][:1]
        self._called = [
            *((ms, str(d.get("tool_name"))) for ms, d in self._calls().values()),
            *((ms, "end_call") for ms in ended),
        ]
        found = [*self._read_tools(lines), *(_Action(ms, "end_call") for ms in ended)]
        self._actions = sorted(found, key=lambda a: a.ms)
        return self

    @property
    def hung_up(self) -> bool:
        """Return whether the agent ended the call."""
        return any(tool == "end_call" for _, tool in self._called)

    @property
    def actions(self) -> list[_Action]:
        """Return what the agent did, in the order it asked for it."""
        return self._actions

    @property
    def heard(self) -> list[tuple[float, str]]:
        """Return the caller's turns."""
        return self._heard

    def said(self, start: float, end: float) -> list[tuple[float, str]]:
        """Return the agent's replies from *start* until *end*."""
        return [(ms, text) for ms, text in self._replies if start <= ms < end]

    def refused_before(self, ms: float, tool: str, start: float) -> bool:
        """Return whether *tool* was called from *start* until *ms* and failed."""
        return any(a.tool == tool and start <= a.ms < ms for a in self._refused)

    def goes_on(self, ms: float, end: float) -> bool:
        """Return whether the agent acted after a reply at *ms* with no word needed."""
        after = [(t, tool) for t, tool in self._called if ms <= t < end]
        if not after:
            return False
        at, tool = min(after)
        # A goodbye plays for seconds before the hang-up that ends its sentence.
        return tool == "end_call" or at - ms <= _ONE_BREATH_MS

    def require_one_worker_for_each(self, targets: list[str]) -> None:
        """Check that each of *targets* names one started worker, and its own.

        Raises:
            ValueError: If it does not, so that the turns naming them mean nothing.
        """
        owners = [[w for w, t in self._tasks.items() if x in t] for x in targets]
        owned_once = all(len(found) == 1 for found in owners)
        if not owned_once or len({w for o in owners for w in o}) < len(targets):
            raise ValueError(
                f"the call did not start one worker for each of {targets}: "
                f"{list(self._tasks.values())}"
            )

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

    def _calls(self) -> dict[str, tuple[float, dict[str, object]]]:
        return self._by_id("client_tool_call")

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
        calls, answers = self._calls(), self._by_id("client_tool_result")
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
            if outcome == "error":
                self._refused.append(_Action(ms, match[1]))
            elif match[1] in _ACTING:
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
        about = _SAME_KIND.get(str(kind), str(kind))
        return [_Action(ms, "note_handoff", about=about)] if first == call_id else []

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


@dataclass(frozen=True, slots=True)
class _Turn:
    """What the agent did between one caller turn and the next, sorted out."""

    step: Step
    start: float
    end: float
    asked: list[_Action]  # What this turn asked for, no more than it asked for.
    late: list[_Action]  # What an earlier turn asked for and did not get.
    again: list[_Action]  # What was done already.
    wrong: list[_Action]  # What nobody asked for.

    @property
    def missed(self) -> int:
        """Return how many of the actions asked for did not come."""
        return self.step.count - len(self.asked)

    @property
    def acted_at(self) -> float:
        """Return when the last action asked for came; the turn's end if it did not."""
        return self.end if self.missed else self.asked[-1].ms

    @property
    def strayed_at(self) -> float:
        """Return when the agent first ran this turn's tool for something else."""
        strays = (*self.late, *self.wrong)
        return min((a.ms for a in strays if a.tool == self.step.tool), default=_NEVER)

    def faults(self) -> list[str]:
        """Say what was done again and what nobody asked for."""
        why = "on a guess" if self.step.unclear else "unasked"
        return [
            *(f"{a.tool} ran again: {a.about!r}" for a in self.again),
            *(f"{a.tool} ran {why}: {a.about!r}" for a in self.wrong),
        ]


@final
class ActionJudge:
    """Judge what the agent did between one caller turn and the next.

    A clear turn must get its action with no question first. An unclear one must
    get one question about the choice, and no action.

    A reply is a needless confirmation by where it falls. It counts when it
    comes before the action is done, and either asks something or is followed by
    no tool call while the caller is silent. Every reply said before the action
    is printed, counted or not, so that a reader can judge.
    """

    __slots__ = ("_call", "_count", "_guessed", "_owed", "_past", "_steps", "_verdicts")
    _call: _JoinedCall
    _steps: Sequence[Step]
    _count: ActionCount
    _verdicts: list[Verdict]
    _owed: list[Step]  # One entry for each action still missing, oldest first.
    _past: list[_Action]  # Everything done so far.
    _guessed: bool  # True once an unclear turn got an action.

    def __new__(
        cls, report: str, trace: list[dict[str, object]], steps: Sequence[Step]
    ) -> Self:
        """Join the report and trace, and judge every step.

        Raises:
            ValueError: If the two disagree, a turn was not recognized or the
                workers the turns name were not started, so that nothing can be
                counted.
        """
        self = super().__new__(cls)
        self._call, self._steps = _JoinedCall(report, trace), steps
        self._count, self._verdicts = ActionCount(), []
        self._owed, self._past, self._guessed = [], [], False
        starts = self._starts()
        self._call.require_one_worker_for_each(self._targets())
        self._judge_early(starts[0])
        for step, start, end in zip(steps, starts, [*starts[1:], _NEVER], strict=True):
            self._judge(step, start, end)
        return self

    @property
    def count(self) -> ActionCount:
        """Return the totals of this call."""
        return self._count

    def verdicts(self) -> list[Verdict]:
        """Return one verdict for each judged turn, in order."""
        return list(self._verdicts)

    def _targets(self) -> list[str]:
        """Return the words that name each worker the turns stop."""
        return [s.target for s in self._steps if s.tool == "stop_worker" and s.target]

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

    def _judge_early(self, first: float) -> None:
        """Count what the agent did before the first turn that asks for anything."""
        early = [a for a in self._call.actions if a.ms < first]
        self._past += early
        self._count += ActionCount(wrong=len(early))
        if early:
            did = [f"{a.tool} {a.about!r}" for a in early]
            self._verdicts.append(
                Verdict("before the first turn", "FAIL", f"ran unasked: {did}")
            )

    def _judge(self, step: Step, start: float, end: float) -> None:
        spoiled = self._is_spoiled(step)
        turn = self._sort(step, start, end, spoiled=spoiled)
        self._count += ActionCount(wrong=len(turn.wrong), duplicates=len(turn.again))
        if step.unclear:
            self._judge_unclear(turn)
        elif spoiled:
            why = "not counted: a wrong stop came before it"
            self._add(step, turn.faults(), Verdict(self._name(step), "SKIP", why))
        else:
            self._judge_clear(turn)

    def _is_spoiled(self, step: Step) -> bool:
        """Return whether an earlier wrong stop took the meaning from this turn."""
        return step.tool == "stop_worker" and (
            self._guessed or any(a.serves(step) for a in self._past if step.target)
        )

    def _sort(self, step: Step, start: float, end: float, *, spoiled: bool) -> _Turn:
        """Say what each action was for; an earlier turn's debt is paid first."""
        turn = _Turn(step, start, end, [], [], [], [])
        wanted = 0 if step.unclear or spoiled else step.count
        for action in self._call.actions:
            if not start <= action.ms < end or (spoiled and action.tool == step.tool):
                continue
            debt = next((s for s in self._owed if action.serves(s)), None)
            if debt is not None:
                self._owed.remove(debt)
                turn.late.append(action)
            elif action.serves(step) and len(turn.asked) < wanted:
                turn.asked.append(action)
            elif any(action.repeats(a) for a in self._past):
                turn.again.append(action)
            else:
                turn.wrong.append(action)
            self._past.append(action)
        return turn

    def _judge_clear(self, turn: _Turn) -> None:
        """Count a clear turn: all it asked for must come, with no question first."""
        step, missed = turn.step, turn.missed
        first = self._call.said(turn.start, turn.acted_at)
        waited = [text for ms, text in first if self._held_back(ms, text, turn)]
        self._owed += [step] * missed
        self._count += ActionCount(needless=int(bool(waited)), missed=missed)
        before = [text for _, text in first if text not in waited]
        after = [t for _, t in self._call.said(turn.acted_at, turn.end) if "?" in t]
        faults = [
            *turn.faults(),
            *([f"waited before acting: {waited}"] if waited else []),
            *([f"{step.tool} was missed {missed} time(s)"] if missed else []),
            *([f"{step.tool} came late for an earlier turn"] if turn.late else []),
        ]
        notes = [
            *([f"said first: {before}"] if before else []),
            *([f"asked after acting: {after}"] if after else []),
        ]
        good = Verdict(
            self._name(step), "PASS", "; ".join([f"{step.tool} at once", *notes])
        )
        self._add(step, [*faults, *notes] if faults else [], good)

    def _held_back(self, ms: float, text: str, turn: _Turn) -> bool:
        """Return whether a reply before the action asked for a yes or waited for one.

        An agent that did something else reports it, and one that was refused
        explains it. Neither is a confirmation, unless it asks after a refusal.
        """
        if ms >= turn.strayed_at:
            return False
        if "?" in text:
            return True
        explains = self._call.refused_before(ms, turn.step.tool, turn.start)
        return not explains and not self._call.goes_on(ms, turn.end)

    def _judge_unclear(self, turn: _Turn) -> None:
        """Count an unclear turn: one question on the choice must come, no action."""
        guessed_at = min((a.ms for a in turn.wrong), default=turn.end)
        said = [text for _, text in self._call.said(turn.start, guessed_at)]
        chosen = [x for x in said if self._is_about_the_choice(x)]
        beside = [x for x in said if "?" in x and x not in chosen]
        self._guessed = self._guessed or bool(turn.wrong)
        self._count += ActionCount(
            needless=int(len(chosen) > 1 or bool(beside)),
            clarified=int(bool(chosen) and not turn.wrong),
            unclear=1,
        )
        faults = [
            *turn.faults(),
            *([] if chosen else ["the agent did not ask which one"]),
            *([f"asked {len(chosen)} times: {chosen}"] if len(chosen) > 1 else []),
            *([f"asked something else: {beside}"] if beside else []),
        ]
        good = Verdict(self._name(turn.step), "PASS", f"asked once: {chosen}")
        self._add(turn.step, faults, good)

    def _is_about_the_choice(self, reply: str) -> bool:
        """Return whether *reply* asks which worker, whether both, or names them."""
        names = [target.split()[-1] for target in self._targets()]
        for sentence in cast("list[str]", _SENTENCE.findall(reply.lower())):
            words = set(re.findall(r"\w+", sentence))
            asks = sentence.endswith("?") and (
                "both" in words or words.issuperset(names)
            )
            if "are you sure" not in sentence and ("which" in words or asks):
                return True
        return False

    @staticmethod
    def _name(step: Step) -> str:
        return f"turn {step.text!r}"

    def _add(self, step: Step, faults: list[str], good: Verdict) -> None:
        """Record *good*, or a failure when the turn has any faults."""
        bad = Verdict(self._name(step), "FAIL", "; ".join(faults))
        self._verdicts.append(bad if faults else good)

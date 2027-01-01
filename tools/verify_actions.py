"""Count how the agent treated each scripted caller turn of a ``vox call``.

``tools/verify_call.py`` places the call; this module joins the report it prints
with the call's trace and says, turn by turn, whether the agent acted at once.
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

_QUESTION: Final = re.compile(r"[^.!?]*\?")
# Asking what comes next holds nothing back, so it is not a confirmation.
_MOVES_ON: Final = re.compile(r"(anything|something|what) else|anything wrong", re.I)
_TOOL_LINE: Final = re.compile(r"tool: (\w+)\((.*)\) -> (ok|error)")


@dataclass(frozen=True, slots=True)
class ActionCount:
    """How the agent treated the caller's turns, over one call or several."""

    needless: int = 0  # Questions asked before acting on a clear turn.
    missed: int = 0  # Actions a clear turn asked for that did not follow it.
    duplicates: int = 0  # Actions done again with nobody asking.
    clarified: int = 0  # Unclear turns that got their question.
    unclear: int = 0  # Unclear turns.

    def __add__(self, other: ActionCount) -> ActionCount:
        """Return the sum of two counts."""
        pairs = zip(astuple(self), astuple(other), strict=True)
        return ActionCount(*(a + b for a, b in pairs))

    def __str__(self) -> str:
        """Return the counts as one line."""
        return (
            f"needless confirmations {self.needless}, missed actions {self.missed}, "
            f"duplicate actions {self.duplicates}, warranted clarifications "
            f"{self.clarified} of {self.unclear}"
        )


@dataclass(frozen=True, slots=True)
class _Action:
    """One successful tool call: when, which tool, and the task it was about."""

    ms: float
    tool: str
    subject: str  # The task of the worker acted on; empty for any other tool.


@final
class ActionJudge:
    """Judge what the agent did between one caller turn and the next.

    The trace gives the order and the report gives the words. Both list the
    same turns and tool calls in the same order, so they are joined by position.
    A question counts as a needless confirmation by where it falls, before the
    action a clear turn asked for, not by its wording.

    A question asked after the action is shown but not counted: the closing
    recap ends with one.
    """

    __slots__ = ("_actions", "_count", "_replies", "_verdicts")
    _actions: list[_Action]
    _replies: list[tuple[float, str]]
    _count: ActionCount
    _verdicts: list[Verdict]

    def __new__(
        cls, report: str, trace: list[dict[str, object]], steps: Sequence[Step]
    ) -> Self:
        """Join the report and trace, and judge every step.

        Raises:
            ValueError: If the two disagree or a turn was not recognized, so
                that nothing can be counted.
        """
        self = super().__new__(cls)
        lines = report.splitlines()
        self._replies = cls._spoken(lines, trace, "agent: ", "agent_response")
        self._actions = cls._read_actions(lines, trace)
        heard = cls._spoken(lines, trace, "user: ", "user_transcript")
        starts = cls._starts(heard, steps, ended=cls._times(trace, "agent_end_call"))
        self._count, self._verdicts = ActionCount(), []
        owed: dict[tuple[str, str], int] = {}
        for step, start, end in zip(steps, starts, [*starts[1:], None], strict=True):
            window = (
                float("inf") if start is None else start,
                float("inf") if end is None else end,
            )
            if step.unclear:
                self._judge_unclear(step, window)
            else:
                self._judge_clear(step, window, owed)
        return self

    @property
    def count(self) -> ActionCount:
        """Return the totals of this call."""
        return self._count

    def verdicts(self) -> list[Verdict]:
        """Return one verdict for each judged turn, in order."""
        return list(self._verdicts)

    @staticmethod
    def _times(trace: list[dict[str, object]], kind: str) -> list[float]:
        return [
            float(ms)
            for row in trace
            if row.get("type") == kind and isinstance(ms := row.get("ms"), int | float)
        ]

    @classmethod
    def _spoken(
        cls, lines: list[str], trace: list[dict[str, object]], prefix: str, kind: str
    ) -> list[tuple[float, str]]:
        """Return the time and words of every turn of one speaker."""
        words = [x.removeprefix(prefix) for x in lines if x.startswith(prefix)]
        times = cls._times(trace, kind)
        if len(words) != len(times):
            raise ValueError(
                f"the report has {len(words)} {prefix.strip()!r} lines but the trace "
                f"has {len(times)} {kind} rows"
            )
        return list(zip(times, words, strict=True))

    @classmethod
    def _read_actions(
        cls, lines: list[str], trace: list[dict[str, object]]
    ) -> list[_Action]:
        """Return the successful tool calls, each with the worker task it was about."""
        calls: dict[str, list[float]] = {}
        for row in trace:
            detail = row.get("detail")
            if row.get("type") == "client_tool_call" and isinstance(detail, dict):
                name = str(cast("dict[str, object]", detail).get("tool_name"))
                calls.setdefault(name, []).extend(cls._times([row], "client_tool_call"))
        started = [
            str(cast("dict[str, object]", row["detail"]).get("worker_id"))
            for row in trace
            if row.get("type") == "worker_started"
            and isinstance(row.get("detail"), dict)
        ]
        tasks: dict[str, str] = {}
        found: list[_Action] = []
        for match in filter(None, map(_TOOL_LINE.fullmatch, lines)):
            tool, arguments = match[1], cls._arguments(match[2])
            if not (times := calls.get(tool)):
                raise ValueError(f"the trace has no row for {match[0]!r}")
            ms = times.pop(0)
            if match[3] == "error":
                continue
            subject = ""
            if tool == "start_worker":
                subject = str(arguments.get("task", "")).lower()
                if started:
                    tasks[started.pop(0)] = subject
            elif worker := str(arguments.get("worker_id", "")):
                subject = next(
                    (t for w, t in tasks.items() if w.startswith(worker)), worker
                )
            found.append(_Action(ms, tool, subject))
        found += [
            _Action(ms, "end_call", "") for ms in cls._times(trace, "agent_end_call")
        ]
        return found

    @staticmethod
    def _arguments(printed: str) -> dict[str, object]:
        """Return the arguments a ``tool:`` line prints, as a Python literal."""
        try:
            value: object = ast.literal_eval(printed)
        except SyntaxError as exc:
            raise ValueError(f"unreadable tool arguments: {printed!r}") from exc
        return cast("dict[str, object]", value) if isinstance(value, dict) else {}

    @staticmethod
    def _starts(
        heard: list[tuple[float, str]], steps: Sequence[Step], *, ended: list[float]
    ) -> list[float | None]:  # None: the agent hung up before this turn.
        """Return when each step's turn was heard.

        Raises:
            ValueError: If a turn is not among those heard, unless the agent
                ended the call before the caller could say it.
        """
        found: list[float | None] = []
        rest = list(heard)
        for step in steps:
            at = next(
                (i for i, (_, x) in enumerate(rest) if re.search(step.heard, x, re.I)),
                None,
            )
            if at is not None:
                found.append(rest[at][0])
                rest = rest[at + 1 :]
            elif ended and not rest:
                found.append(None)
            else:
                raise ValueError(
                    f"the turn {step.text!r} was not recognized; heard after the "
                    f"turn before it: {[x for _, x in rest]}"
                )
        return found

    def _questions(self, start: float, end: float) -> list[str]:
        """Return what each reply from *start* until *end* asks, one entry a reply."""
        asked = [
            " ".join(
                q.strip()
                for q in cast("list[str]", _QUESTION.findall(text))
                if not _MOVES_ON.search(q)
            )
            for ms, text in self._replies
            if start <= ms < end
        ]
        return [q for q in asked if q]

    def _in(self, window: tuple[float, float], tool: str) -> list[_Action]:
        start, end = window
        return [a for a in self._actions if a.tool == tool and start <= a.ms < end]

    def _judge_clear(
        self,
        step: Step,
        window: tuple[float, float],
        owed: dict[tuple[str, str], int],
    ) -> None:
        """Count a clear turn: the action must come, once, with no question first.

        An action that an earlier turn asked for may arrive late. It pays what
        that turn is owed in *owed* and is not a duplicate.
        """
        done = self._in(window, step.tool)
        right = [a for a in done if step.target in a.subject]
        wrong = [a.subject for a in done if step.target not in a.subject]
        acted = min((a.ms for a in right), default=window[1])
        asked = self._questions(window[0], acted)
        missed = max(0, step.count - len(right))
        spare = max(0, len(right) - step.count)
        key = (step.tool, step.target)
        late = min(spare, owed.get(key, 0))
        extra = spare - late
        owed[key] = owed.get(key, 0) - late + missed
        self._count += ActionCount(len(asked), missed, extra)
        faults = [
            *(f"asked before acting: {q!r}" for q in asked),
            *([f"{step.tool} was missed {missed} time(s)"] if missed else []),
            *([f"{step.tool} ran {extra} extra time(s)"] if extra else []),
            *(f"{step.tool} acted on the wrong worker: {w!r}" for w in wrong),
        ]
        later = self._questions(acted, window[1]) if right else []
        note = f"; asked after acting: {later}" if later else ""
        self._add(step, faults, f"{step.tool} at once{note}")

    def _judge_unclear(self, step: Step, window: tuple[float, float]) -> None:
        """Count an unclear turn: one question must come, and no action."""
        asked = self._questions(*window)
        guessed = self._in(window, step.tool)
        clarified = bool(asked) and not guessed
        self._count += ActionCount(
            needless=max(0, len(asked) - 1), clarified=int(clarified), unclear=1
        )
        faults = [
            *([] if asked else ["the agent did not ask which one"]),
            *([f"asked {len(asked)} times: {asked}"] if len(asked) > 1 else []),
            *(f"{a.tool} ran on a guess: {a.subject!r}" for a in guessed),
        ]
        self._add(step, faults, f"asked once: {asked}")

    def _add(self, step: Step, faults: list[str], good: str) -> None:
        name = f"turn {step.text!r}"
        self._verdicts.append(
            Verdict(name, "FAIL", "; ".join(faults))
            if faults
            else Verdict(name, "PASS", good)
        )

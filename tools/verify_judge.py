"""Judge the end-of-call report ``vox call`` prints against the expectations.

``tools/verify_call.py`` places the call; this module reads what came back and
names each expectation as PASS, FAIL or SKIP, with the reason.
"""

from __future__ import annotations

import ast
import re
from dataclasses import astuple, dataclass
from typing import TYPE_CHECKING, Final, Literal, Self, cast, final

if TYPE_CHECKING:
    from collections.abc import Sequence

    from verify_script import Step
    from verify_workers import Cleanup

__all__ = [
    "STATUS_ASKED",
    "TIMEOUT_EXIT",
    "ActionCount",
    "ActionJudge",
    "HandoffJudge",
    "Judge",
    "SessionJudge",
    "Verdict",
    "is_final",
]

_OLD_OPENER: Final = re.compile(r"start,? steer,? check,? and stop coding", re.I)
_NAG: Final = re.compile(r"are you (still )?there|still there", re.I)
_MARKDOWN: Final = re.compile(r"(^|\s)#{1,6}\s|\*\*|`|^\s*[-*]\s", re.M)
# The scripted status question, or the contraction speech recognition may give.
STATUS_ASKED: Final = re.compile(r"what the worker(?:'s| is) doing", re.I)
# The words the agent may speak for a worker; the launch phase is not one.
_WORKER_STATES: Final = ("working", "blocked", "idle", "finished")
_FINAL_STATES: Final = ("call ended", "call failed")
TIMEOUT_EXIT: Final = 124  # ``timeout`` killed an idle scripted call: its normal end.

type Status = Literal["PASS", "FAIL", "SKIP"]


def is_final(status: str) -> bool:
    """Return whether ``vox call status`` text reports a call that has ended."""
    first = status.splitlines()[0] if status.strip() else ""
    return first.startswith(_FINAL_STATES)


@dataclass(frozen=True, slots=True)
class Verdict:
    """One expectation, its outcome and why."""

    name: str
    status: Status
    why: str


@final
class Judge:
    """Read the end-of-call report ``vox call`` prints and judge eight expectations."""

    __slots__ = (
        "_agent",
        "_cleanup",
        "_ended",
        "_launch_exit",
        "_output",
        "_report",
        "_search_key",
        "_tools",
        "_trace",
        "_users",
    )
    _report: str
    _output: str
    _search_key: bool
    _agent: list[str]
    _tools: list[str]
    _users: list[str]  # What the caller said, in order, as the report has it.
    _ended: bool
    _launch_exit: int | None  # None: the launch never returned.
    _trace: list[dict[str, object]] | None  # None: no trace was read.
    _cleanup: Cleanup | None  # None: no worker cleanup was attempted.

    def __new__(
        cls,
        report: str,
        output: str,
        *,
        search_key: bool,
        launch_exit: int | None,
        trace: list[dict[str, object]] | None = None,
        cleanup: Cleanup | None = None,
    ) -> Self:
        """Bind the report, the call's other output and whether search is set up."""
        self = super().__new__(cls)
        self._report, self._output, self._search_key = report, output, search_key
        self._trace, self._cleanup = trace, cleanup
        self._launch_exit = launch_exit
        self._agent, self._tools, self._ended, self._users = self._parse(report)
        return self

    @staticmethod
    def _parse(report: str) -> tuple[list[str], list[str], bool, list[str]]:
        """Return agent replies (continuations joined), tool lines, ended, users."""
        agent: list[str] = []
        tools: list[str] = []
        users: list[str] = []
        ended = False
        in_reply = False
        for line in report.splitlines():
            if line.startswith("agent: "):
                agent.append(line[len("agent: ") :])
                in_reply = True
            elif line.startswith(("user: ", "tool: ", "trace: ", "call ")):
                in_reply = False
                if line.startswith("tool: "):
                    tools.append(line)
                elif line.startswith("user: "):
                    users.append(line[len("user: ") :])
            elif line.startswith("ended by "):
                in_reply, ended = False, True
            elif line.strip() and in_reply:
                agent[-1] += " " + line.strip()
        return agent, tools, ended, users

    def verdicts(self) -> list[Verdict]:
        """Return the eight expectations in order."""
        return [
            self._greeting(),
            self._docs(),
            self._plain_words(),
            self._search(),
            self._worker_status(),
            self._worker_cleanup(),
            self._silence(),
            self._clean_end(),
        ]

    def _greeting(self) -> Verdict:
        first = self._agent[0] if self._agent else ""
        if not first:
            return Verdict("greeting", "FAIL", "the agent said nothing")
        if _OLD_OPENER.search(first):
            return Verdict("greeting", "FAIL", f"old workers opener: {first!r}")
        if "vox" not in first.lower():
            return Verdict("greeting", "FAIL", f"not the greeting: {first!r}")
        return Verdict("greeting", "PASS", first)

    def _docs(self) -> Verdict:
        calls = [t for t in self._tools if t.startswith("tool: read_docs(")]
        if not calls:
            return Verdict("docs", "FAIL", "read_docs was never called")
        if any(not c.endswith("-> ok") for c in calls):
            return Verdict("docs", "FAIL", f"read_docs errored: {calls}")
        if not self._replied_after("read_docs"):
            return Verdict(
                "docs", "FAIL", "no agent reply followed the read_docs result"
            )
        return Verdict(
            "docs", "PASS", f"{len(calls)} read_docs call(s) ok, then a reply"
        )

    def _replied_after(self, tool: str) -> bool:
        """Return whether an agent reply follows the tool's successful result."""
        if self._trace is None:
            return False
        results = [
            t for r in self._trace if (t := self._result_time(r, tool)) is not None
        ]
        return bool(results) and any(
            ms > min(results) for ms in self._times("agent_response")
        )

    def _status_window(self) -> tuple[float, float]:
        """Return when the scripted status turn was open: its start to the next turn.

        The report's caller lines and the trace's ``user_transcript`` rows are
        the same turns in the same order, so the report names which row asked.

        Raises:
            ValueError: If the question was never heard or the two disagree.
        """
        asked = [i for i, said in enumerate(self._users) if STATUS_ASKED.search(said)]
        if not asked:
            raise ValueError("the status question was never heard in the report")
        turns = sorted(self._times("user_transcript"))
        if len(turns) != len(self._users):
            raise ValueError(
                f"the trace has {len(turns)} caller turns but the report "
                f"has {len(self._users)}, so the status turn cannot be found"
            )
        start = turns[asked[0]]
        later = turns[asked[0] + 1 :]
        return start, later[0] if later else float("inf")

    def _answered_in(self, window: tuple[float, float]) -> bool:
        """Return whether a worker_status result and a reply both fall in the window."""
        start, end = window
        results = [
            t
            for r in self._trace or []
            if (t := self._result_time(r, "worker_status")) is not None
        ]
        replies = self._times("agent_response")
        return any(start < t < end and t < ms < end for t in results for ms in replies)

    def _times(self, kind: str) -> list[float]:
        """Return the trace time of every row of one type."""
        return [
            float(ms)
            for r in self._trace or []
            if r.get("type") == kind and isinstance(ms := r.get("ms"), int | float)
        ]

    @staticmethod
    def _result_time(row: dict[str, object], tool: str) -> float | None:
        """Return the time of a successful result row for *tool*, else None."""
        detail = row.get("detail")
        ms = row.get("ms")
        if (
            row.get("type") != "agent_tool_response"
            or not isinstance(detail, dict)
            or not isinstance(ms, int | float)
        ):
            return None
        fields = cast("dict[str, object]", detail)
        if fields.get("tool_name") != tool or fields.get("is_error"):
            return None
        return float(ms)

    def _plain_words(self) -> Verdict:
        marked = [t for t in self._agent if _MARKDOWN.search(t)]
        if marked:
            return Verdict("plain words", "FAIL", f"markdown spoken: {marked[0]!r}")
        return Verdict("plain words", "PASS", "no markdown in any agent reply")

    def _search(self) -> Verdict:
        if not self._search_key:
            return Verdict("search", "SKIP", "search not configured (no EXA_API_KEY)")
        calls = [t for t in self._tools if t.startswith("tool: search_web(")]
        if not calls:
            return Verdict("search", "FAIL", "search_web was never called")
        if any(not c.endswith("-> ok") for c in calls):
            return Verdict("search", "FAIL", f"search_web errored: {calls}")
        return Verdict("search", "PASS", f"{len(calls)} search_web call(s) ok")

    def _worker_status(self) -> Verdict:
        name = "worker status"
        if fault := self._tool_fault(("start_worker", "worker_status")):
            return Verdict(name, "FAIL", fault)
        if self._trace is None:
            return Verdict(name, "FAIL", "no trace to read the worker_status result")
        started = {d.get("worker_id") for d in self._details("worker_started")}
        if not started:
            return Verdict(name, "FAIL", "the trace shows no worker started")
        readings = self._details("worker_status_result")
        if not readings:
            return Verdict(name, "FAIL", "the trace holds no worker_status result")
        if fault := self._readings_fault(readings, started):
            return Verdict(name, "FAIL", fault)
        try:
            window = self._status_window()
        except ValueError as exc:
            return Verdict(name, "FAIL", str(exc))
        if not self._answered_in(window):
            return Verdict(
                name,
                "FAIL",
                "no worker_status result and spoken reply fell inside the "
                "scripted status turn",
            )
        states = ", ".join(str(r["state"]) for r in readings)
        return Verdict(name, "PASS", f"worker_status returned {states} with activity")

    def _tool_fault(self, tools: tuple[str, ...]) -> str:
        """Return why the first of *tools* never ran or errored, else ''."""
        for tool in tools:
            calls = [t for t in self._tools if t.startswith(f"tool: {tool}(")]
            if not calls:
                return f"{tool} was never called"
            if any(not c.endswith("-> ok") for c in calls):
                return f"{tool} errored: {calls}"
        return ""

    def _details(self, kind: str) -> list[dict[str, object]]:
        """Return the detail objects of the trace rows of *kind*, in order."""
        return [
            cast("dict[str, object]", row["detail"])
            for row in self._trace or []
            if row.get("type") == kind and isinstance(row.get("detail"), dict)
        ]

    @classmethod
    def _readings_fault(
        cls, readings: list[dict[str, object]], started: set[object]
    ) -> str:
        """Return what is wrong with the first bad worker_status reading, else ''."""
        for reading in readings:
            if reading.get("worker_id") not in started:
                return f"status is for a worker this call never started: {reading}"
            if fault := cls._reading_fault(reading):
                return f"{fault}: {reading}"
        return ""

    @staticmethod
    def _reading_fault(fields: dict[str, object]) -> str:
        """Return what is wrong with a traced worker_status result, else ''."""
        if fields.get("state") not in _WORKER_STATES:
            return "state is not working, blocked, idle or finished"
        lifecycle = fields.get("lifecycle")
        if not isinstance(lifecycle, str) or not lifecycle:
            return "no lifecycle"
        activity = fields.get("activity")
        if not isinstance(activity, dict):
            return "activity is not an object"
        files = cast("dict[str, object]", activity).get("files")
        if not isinstance(files, list) or not all(
            isinstance(f, str) for f in cast("list[object]", files)
        ):
            return "activity has no files list"
        return ""

    def _worker_cleanup(self) -> Verdict:
        name = "worker cleanup"
        cleanup = self._cleanup
        if cleanup is None:
            return Verdict(name, "FAIL", "no worker cleanup was attempted")
        found = [*cleanup.problems, *(row.describe() for row in cleanup.unproven)]
        found += self._left_running(cleanup)
        if found:
            return Verdict(name, "FAIL", "; ".join(found))
        if not cleanup.started:
            return Verdict(name, "FAIL", "the call started no worker to stop")
        stops = [t for t in self._tools if t.startswith("tool: stop_worker(")]
        if not any(t.endswith("-> ok") for t in stops):
            return Verdict(name, "FAIL", f"stop_worker never succeeded: {stops}")
        note = ""
        if cleanup.ignored:
            ids = ", ".join(row.id for row in cleanup.ignored)
            note = f"; {ids} appeared and already ended (not ours to judge)"
        return Verdict(
            name, "PASS", f"stop_worker ok; no started worker still running{note}"
        )

    @staticmethod
    def _left_running(cleanup: Cleanup) -> list[str]:
        """Say who was left running, and what this run's stop achieved for each."""
        said = {
            "; this run stopped it": [
                w for w in cleanup.left_running if w in cleanup.stopped
            ],
            "; this run's stop could not be confirmed": [
                w for w in cleanup.left_running if w in cleanup.unconfirmed
            ],
            " and stopping it failed": [
                w
                for w in cleanup.left_running
                if w not in cleanup.stopped and w not in cleanup.unconfirmed
            ],
        }
        found: list[str] = []
        for outcome, workers in said.items():
            if not workers:
                continue
            found.append(f"the agent left {', '.join(workers)} running{outcome}")
        return found

    def _silence(self) -> Verdict:
        nags = [t for t in self._agent if _NAG.search(t)]
        if nags:
            return Verdict("silence", "FAIL", f"the agent nagged: {nags[0]!r}")
        return Verdict("silence", "PASS", "no 'are you there' in the whole call")

    def _clean_end(self) -> Verdict:
        if not is_final(self._report):
            return Verdict("clean end", "FAIL", "the call was still live when judged")
        if "RuntimeWarning" in self._output or "Traceback" in self._output:
            return Verdict("clean end", "FAIL", "warning or traceback on hang-up")
        if self._launch_exit is None:
            return Verdict("clean end", "FAIL", "vox call did not return")
        if self._launch_exit not in (0, TIMEOUT_EXIT):
            return Verdict(
                "clean end", "FAIL", f"vox call finished with exit {self._launch_exit}"
            )
        if not self._ended:
            return Verdict("clean end", "FAIL", "the report names no end of the call")
        return Verdict("clean end", "PASS", "ended without a warning")


@final
class HandoffJudge:
    """Judge the report of a briefed call: did its handoff come back, and right?

    ``complete`` expects the person's answer to be noted and the agent to end the
    call; ``partial`` expects a call cut before any answer to say so and to
    list the question as not discussed. Only a real agent proves that the
    brief reached it, that it asked and that it called ``note_handoff``.
    """

    __slots__ = (
        "_agent",
        "_kind",
        "_lines",
        "_marker",
        "_question",
        "_trace",
    )
    _kind: Literal["complete", "partial"]
    _lines: list[str]
    _agent: list[str]
    _question: str  # The id of the brief's question: a word only the brief holds.
    _marker: str  # Text only the brief holds: it must not reach the trace.
    _trace: list[dict[str, object]] | None  # None: no trace was read.

    def __new__(
        cls,
        report: str,
        kind: Literal["complete", "partial"],
        *,
        question: str,
        marker: str,
        trace: list[dict[str, object]] | None,
    ) -> Self:
        """Bind the end-of-call report and what the brief held."""
        self = super().__new__(cls)
        self._kind, self._lines = kind, report.splitlines()
        self._question, self._marker = question, marker
        self._trace = trace
        self._agent = [
            x[len("agent: ") :] for x in self._lines if x.startswith("agent: ")
        ]
        return self

    def verdicts(self) -> list[Verdict]:
        """Return the expectations of this scenario, in order."""
        if self._kind == "partial":
            return [self._partial(), self._unresolved(), self._ended()]
        return [
            self._names_the_topic(),
            self._noted(),
            self._sealed_complete(),
            self._answer(),
            self._corrected(),
            self._no_worker(),
            self._ended_by_agent(),
            self._brief_not_traced(),
        ]

    def _has(self, prefix: str) -> list[str]:
        return [x for x in self._lines if x.startswith(prefix)]

    def _names_the_topic(self) -> Verdict:
        # Voxd speaks the opener (which names the topic) before the agent sees
        # anything, so only a later turn can show the agent holds the brief.
        name = "topic"
        said = " ".join(self._agent[1:]).lower()
        if self._question.lower() in said:
            return Verdict(name, "PASS", "the agent asked about the brief's question")
        return Verdict(
            name, "FAIL", f"the agent never mentioned {self._question!r}: {said!r}"
        )

    def _noted(self) -> Verdict:
        name = "note"
        calls = self._has("tool: note_handoff(")
        if not calls:
            return Verdict(name, "FAIL", "note_handoff was never called")
        if not any(c.endswith("-> ok") for c in calls):
            return Verdict(name, "FAIL", f"note_handoff never succeeded: {calls}")
        return Verdict(name, "PASS", f"{len(calls)} note_handoff call(s)")

    def _sealed_complete(self) -> Verdict:
        name = "handoff complete"
        if "handoff: complete" in self._lines:
            return Verdict(name, "PASS", "handoff: complete")
        found = self._has("handoff")
        return Verdict(name, "FAIL", f"no 'handoff: complete' line: {found}")

    def _answer(self) -> Verdict:
        name = "answer"
        want = f"handoff answer {self._question} [B] "
        found = [x for x in self._lines if x.startswith(want)]
        if found:
            return Verdict(name, "PASS", found[0])
        return Verdict(name, "FAIL", f"no {want!r} line: {self._has('handoff answer')}")

    def _corrected(self) -> Verdict:
        name = "correction"
        kept = self._has("handoff instruction: ")
        if len(kept) == 1 and "winter" in kept[0].lower():
            return Verdict(name, "PASS", kept[0])
        return Verdict(name, "FAIL", f"want one instruction, for winter: {kept}")

    def _no_worker(self) -> Verdict:
        started = self._has("tool: start_worker(")
        if started:
            return Verdict(
                "no worker", "FAIL", f"a clarification call delegated: {started}"
            )
        return Verdict("no worker", "PASS", "no start_worker call")

    def _ended_by_agent(self) -> Verdict:
        if "ended by agent" in self._lines:
            return Verdict("ended by agent", "PASS", "ended by agent")
        return Verdict("ended by agent", "FAIL", f"{self._has('ended by')!r}")

    def _brief_not_traced(self) -> Verdict:
        name = "brief not in trace"
        if self._trace is None:
            return Verdict(name, "FAIL", "no trace to check the brief is absent from")
        if self._marker in repr(self._trace):
            return Verdict(name, "FAIL", "the brief's background is in the trace")
        return Verdict(name, "PASS", "the brief's background is not in the trace")

    def _partial(self) -> Verdict:
        name = "handoff partial"
        found = [x for x in self._lines if x.startswith("handoff: partial (")]
        if found and not found[0].endswith("()"):
            return Verdict(name, "PASS", found[0])
        return Verdict(
            name, "FAIL", f"no 'handoff: partial (reason)': {self._has('handoff')}"
        )

    def _unresolved(self) -> Verdict:
        name = "unresolved"
        want = f"handoff unresolved {self._question} (not discussed)"
        if any(x.startswith(want) for x in self._lines):
            return Verdict(name, "PASS", want)
        return Verdict(name, "FAIL", f"no {want!r}: {self._has('handoff unresolved')}")

    def _ended(self) -> Verdict:
        # The partial scenario is a cut: an agent that ended the call itself
        # did not leave the handoff partial for the reason under test.
        name = "ended"
        ends = [x for x in self._lines if x.startswith("ended by ")]
        if any(x in {"ended by caller", "ended by peer"} for x in ends):
            return Verdict(name, "PASS", f"the call was cut: {ends[0]}")
        return Verdict(name, "FAIL", f"the call was not cut by the caller: {ends}")


@final
class SessionJudge:
    """Judge a call placed from a stored session: seed answers, history looks up.

    ``seed`` asks a first-minute question the system prompt already answers: the
    agent must answer it without the lookup. ``history`` asks about the session's
    first exchange, far outside the seed: the agent must call ``session_history``
    and answer from what it returned, never from a guess or a worker.
    """

    __slots__ = ("_kind", "_lines", "_trace")
    _kind: Literal["seed", "history"]
    _lines: list[str]
    _trace: list[dict[str, object]] | None  # None: no trace was read.

    def __new__(
        cls,
        report: str,
        kind: Literal["seed", "history"],
        *,
        trace: list[dict[str, object]] | None = None,
    ) -> Self:
        """Bind the end-of-call report and launch output, joined, and the trace."""
        self = super().__new__(cls)
        self._kind, self._lines, self._trace = kind, report.splitlines(), trace
        return self

    def verdicts(self) -> list[Verdict]:
        """Return the expectations of this scenario, in order."""
        first = (
            [self._answered_from_the_seed(), self._no_lookup()]
            if self._kind == "seed"
            else [self._looked_it_up(), self._before_answering(), self._from_history()]
        )
        return [self._context(), *first, self._no_worker(), self._no_error()]

    def _spoken(self) -> list[tuple[int, str]]:
        """Return the agent's lines after its opener, with their positions."""
        said = [(n, x) for n, x in enumerate(self._lines) if x.startswith("agent: ")]
        return said[1:]

    def _lookups(self) -> list[int]:
        return [
            n
            for n, x in enumerate(self._lines)
            if x.startswith("tool: session_history(")
        ]

    def _context(self) -> Verdict:
        if "context: this session" in self._lines:
            return Verdict("context", "PASS", "the call knew its session")
        return Verdict("context", "FAIL", "no 'context: this session' line")

    def _answered_from_the_seed(self) -> Verdict:
        name = "answered from the seed"
        said = " ".join(x for _, x in self._spoken()).lower()
        if "importer" in said:
            return Verdict(name, "PASS", "the agent named the importer work")
        return Verdict(name, "FAIL", f"the agent never named the importer: {said!r}")

    def _no_lookup(self) -> Verdict:
        name = "no lookup"
        if lookups := self._lookups():
            return Verdict(name, "FAIL", f"session_history was called: {lookups}")
        return Verdict(name, "PASS", "answered with no history lookup")

    def _looked_it_up(self) -> Verdict:
        name = "looked it up"
        calls = [self._lines[n] for n in self._lookups()]
        if any(c.endswith("-> ok") for c in calls):
            return Verdict(name, "PASS", f"{len(calls)} session_history call(s)")
        return Verdict(name, "FAIL", f"session_history never succeeded: {calls}")

    def _before_answering(self) -> Verdict:
        """Order the lookup and the answer by the trace.

        The report prints every tool line after the transcript, so only the trace
        says which came first: the answer is the agent line that holds the
        decision, and the trace's agent responses are in the same order.
        """
        name = "before answering"
        lines = [x for x in self._lines if x.startswith("agent: ")]
        answered = next(
            (n for n, x in enumerate(lines) if "seasonal" in x.lower()), None
        )
        rows = self._trace or []
        looked = next(
            (
                cast("float", r["ms"])
                for r in rows
                if r.get("type") == "client_tool_call"
                and "session_history" in str(r.get("detail"))
            ),
            None,
        )
        responses = [r for r in rows if r.get("type") == "agent_response"]
        if looked is None or answered is None or answered >= len(responses):
            return Verdict(name, "FAIL", "the trace cannot order the lookup and answer")
        if cast("float", responses[answered]["ms"]) > looked:
            return Verdict(name, "PASS", "the answer came after the lookup")
        return Verdict(name, "FAIL", "the agent answered before it looked")

    def _from_history(self) -> Verdict:
        name = "answered from history"
        said = " ".join(x for _, x in self._spoken()).lower()
        if "seasonal" in said:
            return Verdict(name, "PASS", "the agent gave the decision it read")
        return Verdict(name, "FAIL", f"the decision is not in what it said: {said!r}")

    def _no_worker(self) -> Verdict:
        name = "no worker"
        started = [x for x in self._lines if x.startswith("tool: start_worker(")]
        if started:
            return Verdict(name, "FAIL", f"a worker was started: {started}")
        return Verdict(name, "PASS", "no worker was started to find the answer")

    def _no_error(self) -> Verdict:
        name = "no error"
        errors = [x for x in self._lines if x.startswith("error: ")]
        if errors:
            return Verdict(name, "FAIL", f"the call reported {errors[0]!r}")
        return Verdict(name, "PASS", "the call reported no error")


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

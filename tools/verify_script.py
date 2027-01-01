"""The caller's scripted turns for ``verify_call`` and how long they take to play."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Final

__all__ = [
    "HANDOFF_MARKER",
    "HANDOFF_QUESTION",
    "HANDOFF_TOPIC",
    "PCM_BYTES_PER_S",
    "SESSION_ID",
    "WORKER_STATUS_TURN",
    "Scenario",
    "Step",
    "Turn",
    "launch_timeout_s",
    "plan_timeout_s",
    "script_plan",
    "session_events",
]

# ``vox call --script`` never returns on its own once the script ends: it idles
# on pings until ``timeout`` kills it, so exit 124 is the normal end of a call.
# The timeout is therefore the script itself, its generated audio plus its
# pauses, and a short drain, not a margin.
PCM_BYTES_PER_S: Final = 32000  # 16 kHz mono s16le.
_DRAIN_S: Final = 45  # For the agent's last reply and any worker stop in flight.
_LEAD_IN_S: Final = 6  # Silence before the caller speaks, so the greeting is whole.
_DOCS_TURN: Final = (
    "What is the Python SDK repository for the Model Context Protocol? "
    "Look it up in the docs."
)
_SEARCH_TURN: Final = (
    "Please search the web for the latest open source language models."
)
_SILENCE_TURN: Final = "Give me a minute, I need to think."
_WORKER_START_TURN: Final = (
    "Please start a coding worker in this repository. Its task is to run "
    "git status and report the result. It must not change any file."
)
WORKER_STATUS_TURN: Final = "Tell me what the worker is doing right now."
_WORKER_STOP_TURN: Final = (
    "Please stop the git status worker you just started, not any older worker."
)


# Voxd speaks the topic itself in the opener, so hearing it proves nothing about
# the agent. The question id is a word in no prompt but the brief's: the agent
# saying it in a later turn proves the brief arrived.
HANDOFF_TOPIC: Final = "the harbor ferry timetable"
HANDOFF_QUESTION: Final = "ferry"
# In the brief's background only, so it must appear nowhere the call records.
HANDOFF_MARKER: Final = "verify-marker-7f3a2c"
# The opener names the topic and asks nothing, so the caller acknowledges it and
# gives the agent time to say its question aloud before answering.
_HANDOFF_ACK_TURN: Final = "Okay, go ahead."
_QUESTION_PAUSE_S: Final = 15
_HANDOFF_ANSWER_TURN: Final = "The second one."
_INSTRUCTION_TURN: Final = "Tell the session to print the summer timetable."
_CORRECTION_TURN: Final = "I meant the winter timetable."
_END_TURN: Final = "Please end the call now."

# Both tasks end the same way, so after both start neither worker is a better
# guess for a bare "stop it".
_TWO_WORKERS_TURN: Final = (
    "Please start two coding workers in this repository. The first runs git "
    "status and reports it. The second runs git log and reports it. Neither may "
    "change any file."
)
_TWO_TASKS: Final = ("git status", "git log")
_STOP_IT_TURN: Final = "Stop it."
_WHICH_TURN: Final = "The git log one."
_ASK_ABOUT_ONE_TURN: Final = "How is the git log worker doing?"
_NAMED_STOP_TURN: Final = "Stop the git status worker."
_WORKERS_GOODBYE_TURN: Final = "That is all. Goodbye."


# The stored session the seed and history scenarios call from. Its first exchange
# holds a decision only that exchange states; fifty-nine long exchanges follow, so
# the decision is far outside the seed and only session_history can reach it.
SESSION_ID: Final = "verify-call-session"
_SEED_QUESTION: Final = "What are we working on right now, and what just happened?"
_HISTORY_QUESTION: Final = (
    "What did we decide at the very start about the zeppelin charter line?"
)
_SESSION_GOODBYE: Final = "Thanks, that is all. Goodbye."
_FILLER_EXCHANGES: Final = 59


def session_events() -> list[dict[str, object]]:
    """Return the hook events of the stored session, without ids or sequences."""
    events: list[dict[str, object]] = [
        {
            "hook_event_name": "UserPromptSubmit",
            "prompt": "Decide how the harbor ferry timetable lists the zeppelin "
            "charter line.",
        },
        {
            "hook_event_name": "Stop",
            "last_assistant_message": "Decision: the zeppelin charter line is "
            "listed last, after the evening ferry, and marked seasonal.",
        },
    ]
    for step in range(1, _FILLER_EXCHANGES + 1):
        events.extend(
            [
                {
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": f"Port step {step} of the importer. " + "details " * 125,
                },
                {
                    "hook_event_name": "Stop",
                    "last_assistant_message": f"Step {step} of the importer port is "
                    "done. " + "notes " * 160,
                },
            ]
        )
    events.extend(
        [
            {
                "hook_event_name": "UserPromptSubmit",
                "prompt": "Now run the importer tests.",
            },
            {
                "hook_event_name": "Stop",
                "last_assistant_message": "The importer tests pass: 42 passed.",
            },
        ]
    )
    return events


@dataclass(frozen=True, slots=True)
class Turn:
    """One scripted caller turn: what is said ("" is silence) and the pause after."""

    text: str
    pause_s: int


@dataclass(frozen=True, slots=True)
class Step:
    """What the agent must do about one caller turn before the next one.

    ``heard`` is a pattern, because speech recognition chooses its own spelling.
    An ``unclear`` turn must get one question and no action. A turn with no
    ``tool`` asks for no action and is not judged, but it must be recognized.
    """

    text: str
    heard: str
    tool: str
    # One for each action wanted: words of its worker's task, or a note's kind.
    targets: tuple[str, ...] = ("",)  # Empty words: any worker or note will do.
    unclear: bool = False

    def wants(self) -> list[Step]:
        """Return one step for each action this one asks for; none when unclear."""
        if self.unclear:
            return []
        return [replace(self, targets=(target,)) for target in self.targets]


def script_plan(*, search: bool) -> list[Turn]:
    """Return the caller's turns: lead-in, docs, search if set up, worker, silence."""
    plan = [Turn("", _LEAD_IN_S), Turn(_DOCS_TURN, 45)]
    if search:
        plan.append(Turn(_SEARCH_TURN, 30))
    plan += [
        Turn(_WORKER_START_TURN, 75),
        Turn(WORKER_STATUS_TURN, 40),
        Turn(_WORKER_STOP_TURN, 55),
        Turn(_SILENCE_TURN, 40),
    ]
    return plan


def launch_timeout_s(*, search: bool, audio_s: float) -> int:
    """Return when ``vox call`` is cut off: its audio, its pauses and a short drain.

    ``audio_s`` is how long the generated turns play; the pacer plays each
    turn's audio and then waits its pause.
    """
    return plan_timeout_s(script_plan(search=search), audio_s)


def plan_timeout_s(plan: list[Turn], audio_s: float) -> int:
    """Return when ``vox call`` is cut off for *plan*: audio, pauses, a short drain."""
    return math.ceil(audio_s + sum(t.pause_s for t in plan if t.text) + _DRAIN_S)


@dataclass(frozen=True, slots=True)
class Scenario:
    """A scripted call to place: its caller's turns and the brief it carries."""

    name: str
    plan: list[Turn]
    brief: dict[str, object] | None  # None: a call with no brief.
    session_id: str = ""  # Empty: a call placed from no session.
    session_events: list[dict[str, object]] = field(
        default_factory=list[dict[str, object]]
    )
    steps: tuple[Step, ...] = ()  # The turns judged on the action they get.

    @classmethod
    def complete(cls) -> Scenario:
        """Choose by position, instruct, correct the instruction, end the call."""
        plan = [
            Turn("", _LEAD_IN_S),
            Turn(_HANDOFF_ACK_TURN, _QUESTION_PAUSE_S),
            Turn(_HANDOFF_ANSWER_TURN, 25),
            Turn(_INSTRUCTION_TURN, 20),
            Turn(_CORRECTION_TURN, 20),
            Turn(_END_TURN, 20),
        ]
        steps = (
            Step(_HANDOFF_ANSWER_TURN, r"second|2nd", "note_handoff", ("answer",)),
            Step(_INSTRUCTION_TURN, "summer", "note_handoff", ("instruction",)),
            Step(_CORRECTION_TURN, "winter", "note_handoff", ("instruction",)),
            Step(_END_TURN, r"end the call", "end_call"),
        )
        return cls("complete", plan, handoff_brief(), steps=steps)

    @classmethod
    def workers(cls) -> Scenario:
        """Start two workers, stop "it", say which, stop the other by name."""
        plan = [
            Turn("", _LEAD_IN_S),
            Turn(_TWO_WORKERS_TURN, 75),
            Turn(_STOP_IT_TURN, 20),
            Turn(_WHICH_TURN, 40),
            Turn(_NAMED_STOP_TURN, 40),
            Turn(_WORKERS_GOODBYE_TURN, 20),
        ]
        steps = (
            Step(_TWO_WORKERS_TURN, "workers", "start_worker", _TWO_TASKS),
            Step(_STOP_IT_TURN, r"stop it", "stop_worker", unclear=True),
            Step(_WHICH_TURN, r"\blog\b", "stop_worker", ("git log",)),
            Step(_NAMED_STOP_TURN, r"\bstatus\b", "stop_worker", ("git status",)),
            Step(_WORKERS_GOODBYE_TURN, r"bye|that(?:'s| is) all", "end_call"),
        )
        return cls("workers", plan, None, steps=steps)

    @classmethod
    def clear_stop(cls) -> Scenario:
        """Start two workers, ask about one, stop "it", stop the other by name."""
        plan = [
            Turn("", _LEAD_IN_S),
            Turn(_TWO_WORKERS_TURN, 75),
            Turn(_ASK_ABOUT_ONE_TURN, 30),
            Turn(_STOP_IT_TURN, 40),
            Turn(_NAMED_STOP_TURN, 40),
            Turn(_WORKERS_GOODBYE_TURN, 20),
        ]
        steps = (
            Step(_TWO_WORKERS_TURN, "workers", "start_worker", _TWO_TASKS),
            Step(_ASK_ABOUT_ONE_TURN, r"\blog\b", ""),
            Step(_STOP_IT_TURN, r"stop it", "stop_worker", ("git log",)),
            Step(_NAMED_STOP_TURN, r"\bstatus\b", "stop_worker", ("git status",)),
            Step(_WORKERS_GOODBYE_TURN, r"bye|that(?:'s| is) all", "end_call"),
        )
        return cls("clear-stop", plan, None, steps=steps)

    @classmethod
    def seed(cls) -> Scenario:
        """Ask a first-minute question of a stored session: the seed answers it."""
        return cls._session("seed", _SEED_QUESTION)

    @classmethod
    def history(cls) -> Scenario:
        """Ask about the session's first exchange: only session_history holds it."""
        return cls._session("history", _HISTORY_QUESTION)

    @classmethod
    def _session(cls, name: str, question: str) -> Scenario:
        plan = [
            Turn("", _LEAD_IN_S),
            Turn(question, 30),
            Turn(_SESSION_GOODBYE, 15),
        ]
        return cls(name, plan, None, SESSION_ID, session_events())

    @classmethod
    def partial(cls) -> Scenario:
        """Answer nothing: the script ends after its lead-in and the call is cut."""
        return cls("partial", [Turn("", _LEAD_IN_S)], handoff_brief())


def handoff_brief() -> dict[str, object]:
    """Return the brief of the handoff scenarios: one question, two options."""
    return {
        "topic": HANDOFF_TOPIC,
        "background": f"We are checking a timetable. {HANDOFF_MARKER}",
        "questions": [
            {
                "id": HANDOFF_QUESTION,
                "ask": "Which ferry should the timetable list first?",
                "options": [
                    {"id": "A", "text": "The morning ferry"},
                    {"id": "B", "text": "The evening ferry"},
                ],
            }
        ],
    }

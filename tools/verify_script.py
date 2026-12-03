"""The caller's scripted turns for ``verify_call`` and how long they take to play."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

__all__ = [
    "HANDOFF_MARKER",
    "HANDOFF_QUESTION",
    "HANDOFF_TOPIC",
    "PCM_BYTES_PER_S",
    "WORKER_STATUS_TURN",
    "Scenario",
    "Turn",
    "launch_timeout_s",
    "plan_timeout_s",
    "script_plan",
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
_HANDOFF_GOODBYE_TURN: Final = "No, that is all. Goodbye."


@dataclass(frozen=True, slots=True)
class Turn:
    """One scripted caller turn: what is said ("" is silence) and the pause after."""

    text: str
    pause_s: int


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

    @classmethod
    def complete(cls) -> Scenario:
        """Acknowledge, answer the one question, hear the recap, say goodbye."""
        plan = [
            Turn("", _LEAD_IN_S),
            Turn(_HANDOFF_ACK_TURN, _QUESTION_PAUSE_S),
            Turn(_HANDOFF_ANSWER_TURN, 25),
            Turn(_HANDOFF_GOODBYE_TURN, 20),
        ]
        return cls("complete", plan, handoff_brief())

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

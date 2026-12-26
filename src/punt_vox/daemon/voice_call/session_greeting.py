"""The spoken opener of a session call: the thread continues, no hello."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.session_block import SessionBlock

__all__ = ["session_greeting"]

_GOAL_CHARS: Final = 140
_REPLY_CHARS: Final = 140
_QUESTION_CHARS: Final = 160
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+")


def session_greeting(
    session: SessionBlock,
    *,
    topic: str | None = None,  # None: no brief, so the opener asks what to do next.
) -> str:
    """Return the opener: the thread, then what needs the person.

    A briefed call names the topic of its notes and asks nothing else: the
    notes carry the questions. An unbriefed call says what is open, and
    asks what to do next when nothing is.
    """
    if topic is not None:
        return (
            f"Picking this back up: I have the notes on {_sentence(topic, _GOAL_CHARS)}"
        )
    return " ".join(["Picking this back up.", *_standing(session), *_open(session)])


def _standing(session: SessionBlock) -> list[str]:
    """Say where the work stands, from the last reply; nothing if none yet."""
    first = _first_sentence(session.reply)
    if not first:
        return []
    return [f"Where we left off: {_sentence(first, _REPLY_CHARS)}"]


def _open(session: SessionBlock) -> list[str]:
    """Say what waits on the person: a question, or a failure and what next."""
    if session.decision:
        question = _sentence(session.decision, _QUESTION_CHARS)
        return [f"I am waiting on you: {question}"]
    failed = session.failed_tool
    failure = [f"A {failed} step failed and is open."] if failed else []
    return [*failure, "What would you like to do?"]


def _first_sentence(text: str) -> str:
    """Return the first sentence of ``text`` on one line; all of it if none ends."""
    line = " ".join(text.split())
    first = _SENTENCE_END.split(line, maxsplit=1)[0]
    return first if any(c.isalnum() for c in first) else line  # Not "...".


def _sentence(text: str, chars: int) -> str:
    """Return ``text`` as one clipped line that ends in a full stop or ellipsis."""
    line = " ".join(text.split())
    ending = "?" if line.endswith("?") else "."
    line = line.rstrip(".!?:;, ")
    if len(line) <= chars:
        return f"{line}{ending}"
    clipped = line[:chars]
    whole_words = clipped.rsplit(" ", 1)[0].rstrip(".!?:;, ")
    # A long URL or identifier leaves the last space near the start: cutting
    # there would say nothing, so keep the character-clipped prefix.
    if len(whole_words) < chars // 2:
        return clipped.rstrip(".!?:;, ") + "…"
    return whole_words + "…"

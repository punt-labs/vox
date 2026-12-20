"""The spoken opener of a session call: the thread continues, no hello."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.session_block import SessionBlock

__all__ = ["SessionGreeting"]

_GOAL_CHARS: Final = 140
_REPLY_CHARS: Final = 140
_QUESTION_CHARS: Final = 160
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+")


@final
class SessionGreeting:
    """Open in the middle of the thread: what we were on, and what is open."""

    __slots__ = ("_session", "_topic")
    _session: SessionBlock
    _topic: str | None  # None: no brief, so the opener asks what to do next.

    def __new__(cls, session: SessionBlock, *, topic: str | None = None) -> Self:
        """Bind the session the call continues and the topic of a brief, if any."""
        self = super().__new__(cls)
        self._session = session
        self._topic = None if topic is None else " ".join(topic.split())
        return self

    def spoken(self) -> str:
        """Return the opener: the thread, then what needs the person.

        A briefed call names the topic of its notes and asks nothing else: the
        notes carry the questions. An unbriefed call says what is open, and
        asks what to do next when nothing is.
        """
        if self._topic is not None:
            notes = self._sentence(self._topic, _GOAL_CHARS)
            return f"Picking this back up: I have the notes on {notes}"
        return " ".join(["Picking this back up.", *self._standing(), *self._open()])

    def _standing(self) -> list[str]:
        """Say where the work stands, from the last reply; nothing if none yet."""
        first = self._first_sentence(self._session.reply)
        if not first:
            return []
        return [f"Where we left off: {self._sentence(first, _REPLY_CHARS)}"]

    def _open(self) -> list[str]:
        """Say what waits on the person: a question, or a failure and what next."""
        if self._session.decision:
            question = self._sentence(self._session.decision, _QUESTION_CHARS)
            return [f"I am waiting on you: {question}"]
        failed = self._session.failed_tool
        failure = [f"A {failed} step failed and is open."] if failed else []
        return [*failure, "What would you like to do?"]

    @staticmethod
    def _first_sentence(text: str) -> str:
        """Return the first sentence of ``text`` on one line; all of it if none ends."""
        line = " ".join(text.split())
        first = _SENTENCE_END.split(line, maxsplit=1)[0]
        return first if any(c.isalnum() for c in first) else line  # Not "...".

    @staticmethod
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

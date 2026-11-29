"""What the agent recently said aloud, and which read-backs a reply was first to say."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["AgentSpeech"]

_RECENT: Final = 8
_ECHO_MIN_WORDS: Final = 4  # A short "yes" is the person; a sentence is an echo.


@final
class AgentSpeech[T]:
    """The agent's latest replies, normalized, and the items its last reply earned.

    An interrupted reply is announced whole and corrected to the part that was
    spoken, so the last reply can be retracted: what it earned is taken back and
    the corrected words are said in its place.
    """

    __slots__ = ("_earned", "_recent")
    _recent: deque[str]
    _earned: list[T]  # What the latest reply was the first to say.

    def __new__(cls) -> Self:
        """Start with nothing said."""
        self = super().__new__(cls)
        self._recent = deque(maxlen=_RECENT)
        self._earned = []
        return self

    def say(self, words: str, earned: Sequence[T]) -> None:
        """Record a reply, and the items it was the first to say."""
        self._recent.append(words)
        self._earned = list(earned)

    def retract(self) -> list[T]:
        """Drop the last reply, as an interruption replaces it; return its earnings."""
        taken_back = self._earned
        self._earned = []
        if self._recent:
            self._recent.pop()
        return taken_back

    def is_echo(self, words: str) -> bool:
        """Return whether a sentence-length transcript is the agent's own speech."""
        if len(words.split()) < _ECHO_MIN_WORDS:
            return False
        return any(f" {words} " in f" {said} " for said in self._recent)

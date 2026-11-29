"""What the agent recently said aloud, by response, and what each reply earned."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["AgentSpeech"]

_RECENT: Final = 8
_ECHO_MIN_WORDS: Final = 4  # A short "yes" is the person; a sentence is an echo.


@final
class AgentSpeech[T]:
    """The agent's latest replies, normalized, each with the items it earned.

    An interrupted reply is announced whole and later corrected to the part that
    was spoken. The correction names its reply, which may no longer be the
    latest, so replies are kept by response id and only the named one is
    retracted: what it earned is taken back and the corrected words are said in
    its place.
    """

    __slots__ = ("_replies",)
    _replies: dict[object, tuple[str, list[T]]]  # Id to the words and earnings.

    def __new__(cls) -> Self:
        """Start with nothing said."""
        self = super().__new__(cls)
        self._replies = {}
        return self

    def say(self, response_id: str | None, words: str, earned: Sequence[T]) -> None:
        """Record a reply and the items it was the first to say.

        A reply with no id cannot be corrected, so it is kept under a key of its
        own.
        """
        key: object = response_id if response_id is not None else object()
        self._replies.pop(key, None)
        self._replies[key] = (words, list(earned))
        while len(self._replies) > _RECENT:
            del self._replies[next(iter(self._replies))]

    def retract(self, response_id: str) -> list[T]:
        """Drop the named reply; return what it earned (nothing if unknown)."""
        reply = self._replies.pop(response_id, None)
        return [] if reply is None else reply[1]

    def holds(self, words: str) -> bool:
        """Return whether any recent reply contains ``words``."""
        return any(words in said for said, _ in self._replies.values())

    def is_echo(self, words: str) -> bool:
        """Return whether a sentence-length transcript is the agent's own speech."""
        if len(words.split()) < _ECHO_MIN_WORDS:
            return False
        return any(f" {words} " in f" {said} " for said, _ in self._replies.values())

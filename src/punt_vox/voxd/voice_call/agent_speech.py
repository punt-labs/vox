"""What the agent recently said aloud, by response, for echo detection."""

from __future__ import annotations

from typing import Final, Self, final

__all__ = ["AgentSpeech"]

_RECENT: Final = 8
_ECHO_MIN_WORDS: Final = 4  # A short "yes" is the person; a sentence is an echo.


@final
class AgentSpeech:
    """The agent's latest replies, normalized, so the person's echo is recognized.

    This is a text history and nothing more: whether a request was read back is
    decided by the evidence each held request keeps, never by what was said
    before it was held. A correction replaces the reply it names, which may no
    longer be the latest.
    """

    __slots__ = ("_replies",)
    _replies: dict[object, str]  # Id to the reply's words, oldest first.

    def __new__(cls) -> Self:
        """Start with nothing said."""
        self = super().__new__(cls)
        self._replies = {}
        return self

    def say(self, response_id: str | None, words: str) -> None:
        """Record a reply, replacing the one with the same id.

        A reply with no id cannot be corrected, so it is kept under a key of its
        own.
        """
        key: object = response_id if response_id is not None else object()
        self._replies.pop(key, None)
        self._replies[key] = words
        while len(self._replies) > _RECENT:
            del self._replies[next(iter(self._replies))]

    def is_echo(self, words: str) -> bool:
        """Return whether a sentence-length transcript is the agent's own speech."""
        if len(words.split()) < _ECHO_MIN_WORDS:
            return False
        return any(f" {words} " in f" {said} " for said in self._replies.values())

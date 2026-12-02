"""The spoken opener of a call: a conversational hello."""

from __future__ import annotations

from typing import Final, Self, final

__all__ = ["CallGreeting"]

_HELLO: Final = "Hi, it's Vox. What are we working on?"
# Spoken, not typed: a TTS engine would read "<path>" aloud, brackets and all.
_ALLOW_HINT: Final = (
    "To have me start coding workers, run vox worker allow "
    "followed by the repository path."
)


@final
class CallGreeting:
    """Greet first, so the caller never has to speak first."""

    __slots__ = ("_has_repositories", "_topic")
    _has_repositories: bool
    _topic: str | None  # None: no brief, so the hello asks what to work on.

    def __new__(cls, projects: tuple[str, ...], *, topic: str | None = None) -> Self:
        """Note whether any repository is allowlisted and what a brief is about."""
        self = super().__new__(cls)
        self._has_repositories = bool(projects)
        self._topic = None if topic is None else " ".join(topic.split())
        return self

    def spoken(self) -> str:
        """Return the hello, with how to allowlist a repository when none is.

        A briefed call names the topic instead and gives no allowlist hint: it
        clarifies, it does not delegate.
        """
        if self._topic is not None:
            return f"Hi, it's Vox. I have the notes on {self._topic.rstrip('.!?')}."
        if self._has_repositories:
            return _HELLO
        return f"{_HELLO} {_ALLOW_HINT}"

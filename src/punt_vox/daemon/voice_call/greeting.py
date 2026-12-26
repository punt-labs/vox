"""The spoken opener of a call: a conversational hello."""

from __future__ import annotations

from typing import Final

__all__ = ["call_greeting"]

_HELLO: Final = "Hi, it's Vox. What are we working on?"
# Spoken, not typed: a TTS engine would read "<path>" aloud, brackets and all.
_ALLOW_HINT: Final = (
    "To have me start coding workers, run vox worker allow "
    "followed by the repository path."
)


def call_greeting(
    projects: tuple[str, ...],
    *,
    topic: str | None = None,  # None: no brief, so the hello asks what to work on.
) -> str:
    """Return the hello, so the caller never has to speak first.

    It says how to allowlist a repository when ``projects`` names none. A
    briefed call names the topic instead and gives no allowlist hint: it
    clarifies, it does not delegate.
    """
    if topic is not None:
        spoken = " ".join(topic.split()).rstrip(".!?")
        return f"Hi, it's Vox. I have the notes on {spoken}."
    return _HELLO if projects else f"{_HELLO} {_ALLOW_HINT}"

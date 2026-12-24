"""Which session, and which agent in it, makes an MCP tool call."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Self, cast, final

__all__ = ["CALLER_ARGUMENT", "CallerFacts"]

# The reserved argument that carries the facts. No tool declares it: the plugin's
# hook adds it to a call, and the server takes it off before the tool sees it.
CALLER_ARGUMENT: Final = "_caller"

_ID: Final = re.compile(r"[A-Za-z0-9_-]{1,256}")


@final
@dataclass(frozen=True, slots=True)
class CallerFacts:
    """The session and agent Claude Code states to a hook.

    They route a call to its session's settings; they do not authenticate it.

    Raises:
        ValueError: If either is blank, over 256 characters, or holds anything
            but ASCII letters, digits, ``_`` and ``-``.
    """

    session_id: str
    agent_id: str

    def __post_init__(self) -> None:
        for name, value in self.to_argument().items():
            if _ID.fullmatch(value) is None:
                msg = f"{CALLER_ARGUMENT}.{name} is not a valid id"
                raise ValueError(msg)

    @classmethod
    def from_argument(cls, value: object) -> Self:
        """Read the reserved argument's value; a malformed one is a ``ValueError``."""
        if not isinstance(value, dict):
            msg = f"{CALLER_ARGUMENT} must be an object"
            raise ValueError(msg)
        facts = cast("dict[str, object]", value)
        session, agent = facts.get("session_id"), facts.get("agent_id")
        if not isinstance(session, str) or not isinstance(agent, str):
            msg = f"{CALLER_ARGUMENT} must name a session_id and an agent_id"
            raise ValueError(msg)
        return cls(session_id=session, agent_id=agent)

    def to_argument(self) -> dict[str, str]:
        """Return the reserved argument's value."""
        return {"session_id": self.session_id, "agent_id": self.agent_id}

"""Which session, which agent in it, and from where, makes an MCP tool call."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Self, final

__all__ = ["CALLER_ARGUMENT", "CallerFacts"]

# The reserved argument that carries the facts. No tool declares it: the plugin's
# hook adds it to a call, and the server takes it off before the tool sees it.
CALLER_ARGUMENT: Final = "_caller"

_ID: Final = re.compile(r"[A-Za-z0-9_-]{1,256}")

# What each fact must look like. No path can hold a NUL byte.
_FORMS: Final = {
    "session_id": _ID,
    "agent_id": _ID,
    "cwd": re.compile(r"/[^\0]*"),
}


@final
@dataclass(frozen=True, slots=True)
class CallerFacts:
    """The session, agent and working directory Claude Code states to a hook.

    They route a call to its session's settings; they do not authenticate it.
    The directory is the session's current one: a session can move to another
    worktree while its MCP server stays where it was started.

    Raises:
        ValueError: If an id is blank, over 256 characters, or holds anything
            but ASCII letters, digits, ``_`` and ``-``, or if the directory is
            not an absolute path.
    """

    session_id: str
    agent_id: str
    cwd: str

    def __post_init__(self) -> None:
        for name, value in self.to_argument().items():
            if _FORMS[name].fullmatch(value) is None:
                msg = f"{CALLER_ARGUMENT}.{name} is malformed"
                raise ValueError(msg)

    @classmethod
    def from_argument(cls, value: object) -> Self:
        """Read the reserved argument's value; a malformed one is a ``ValueError``."""
        match value:
            case {"session_id": str(session), "agent_id": str(agent), "cwd": str(cwd)}:
                return cls(session_id=session, agent_id=agent, cwd=cwd)
            case _:
                msg = f"{CALLER_ARGUMENT} must name a session_id, an agent_id and a cwd"
                raise ValueError(msg)

    def to_argument(self) -> dict[str, str]:
        """Return the reserved argument's value."""
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "cwd": self.cwd,
        }

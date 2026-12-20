"""The Claude Code session a ``vox call`` is placed from."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["CallSession"]

_VARIABLE: Final = "CLAUDE_CODE_SESSION_ID"


@final
class CallSession:
    """The session ID that lets voxd open the call where the session left off.

    The ID comes from the environment of the command the session ran, never
    from the working directory: two sessions in one repository would be
    ambiguous.
    """

    __slots__ = ("_id",)
    _id: str | None  # None: a call placed outside a session.

    def __new__(cls, session_id: str | None) -> Self:
        """Keep a nonblank ID; a blank one is no session."""
        self = super().__new__(cls)
        self._id = (session_id or "").strip() or None
        return self

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> Self:
        """Read the session ID from ``env``, defaulting to the process's own."""
        return cls((os.environ if env is None else env).get(_VARIABLE))

    def wire(self) -> dict[str, object]:
        """Return the ``call_start`` field naming the session; empty outside one."""
        return {} if self._id is None else {"session_id": self._id}

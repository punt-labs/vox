"""The originating session of a ``vox`` command."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.hook_session_id import require_session_id

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ShellSession"]

_VARIABLE: Final = "CLAUDE_CODE_SESSION_ID"


@final
class ShellSession:
    """The ID that lets voxd act for the session, or none in a plain shell.

    A call opens where the session left off, and a vibe is that session's own.

    Native calls supply the host-qualified ID directly. Otherwise the shell
    supplies the Claude ID. Never infer it from a shared working directory.
    """

    __slots__ = ("_id",)
    _id: str | None  # None: a command run outside a session.

    def __new__(cls, session_id: str | None) -> Self:
        """Keep a nonblank ID; a blank one is no session."""
        self = super().__new__(cls)
        self._id = (session_id or "").strip() or None
        return self

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> Self:
        """Read the session ID from ``env``, defaulting to the process's own."""
        return cls((os.environ if env is None else env).get(_VARIABLE))

    @classmethod
    def for_call(cls, sessions: tuple[str, ...]) -> Self:
        """Bind one explicit native origin or inherit Claude on omission only.

        Raises:
            ValueError: For repeated, unqualified, blank or oversized origins.
        """
        if not sessions:
            return cls.from_environment()
        if len(sessions) != 1:
            raise ValueError("supply --session only once")
        origin = require_session_id(sessions[0], "--session")
        host, _, identifier = origin.partition(":")
        if host not in ("pi", "opencode") or not identifier.strip():
            raise ValueError("expected pi:<id> or opencode:<id>")
        if identifier != identifier.strip():
            raise ValueError("session ID cannot start or end with whitespace")
        return cls(origin)

    @property
    def id(self) -> str | None:
        """Return the session's ID; ``None`` in a plain shell."""
        return self._id

    def wire(self) -> dict[str, object]:
        """Return the ``call_start`` field naming the session; empty outside one."""
        return {} if self._id is None else {"session_id": self._id}

"""The common hook-stdin envelope: the session's id and ``cwd``.

The cwd stays text here; the code that touches the file system makes it a path.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import ClassVar

logger = logging.getLogger(__name__)

# Non-empty and free of NUL, the one byte no path can hold.
_PATH_TEXT = re.compile(r"[^\x00]+")
_LOG_FIELD_LIMIT = 64
_TRUNCATED = "...[truncated]"
# unicode_escape turns one astral character into ten (\\UXXXXXXXX), so this is
# the longest loggable() can return; inheriting readers must accept that much.
_LOGGABLE_MAX_LENGTH = _LOG_FIELD_LIMIT * 10 + len(_TRUNCATED)


@dataclass(frozen=True, slots=True)
class HookEnvelope:
    """The fields every Claude Code hook payload shares on stdin.

    Those are ``cwd``, the session's working directory, and ``session_id``.
    Continuous-mode events (PreCompact, UserPromptSubmit,
    SubagentStart/Stop, SessionEnd) carry no event-specific fields the
    hooks use, so they parse straight into an envelope to learn which
    session fired and where it works.
    """

    LOGGABLE_MAX_LENGTH: ClassVar[int] = _LOGGABLE_MAX_LENGTH

    cwd: str | None  # PY-TS-14: absent for pre-field / malformed payloads
    session_id: str = ""  # empty when the payload names no session

    @classmethod
    def parse(cls, data: dict[str, object]) -> HookEnvelope:
        """Return the common envelope extracted from raw hook data."""
        session = data.get("session_id")
        return cls(
            cwd=cls.cwd_of(data),
            session_id=session if isinstance(session, str) else "",
        )

    @staticmethod
    def cwd_of(data: dict[str, object]) -> str | None:
        """Return the session cwd text from raw hook data, or None when absent.

        Claude Code puts the session's working directory on every hook
        stdin payload as a top-level ``cwd`` string.  ``None`` is the
        documented contract (PY-TS-14): a payload that predates the
        field or arrives malformed carries no cwd, and the caller
        treats that as unconfigured rather than guessing.
        """
        raw = data.get("cwd")
        # A NUL byte cannot be a path: treat it as no cwd rather than crash.
        if isinstance(raw, str) and _PATH_TEXT.fullmatch(raw):
            return raw
        return None

    @staticmethod
    def loggable(text: str) -> str:
        """Return *text* safe for one log line: capped, escaped, never empty.

        Hook input is untrusted: a newline or control character would forge
        extra log lines, and an unbounded value would bloat the log.
        """
        if not text:
            return "none"
        shown = text[:_LOG_FIELD_LIMIT]
        escaped = shown.encode("unicode_escape").decode("ascii")
        return escaped + _TRUNCATED if len(text) > _LOG_FIELD_LIMIT else escaped

    @staticmethod
    def warn_wrong_type(key: str, value: object) -> None:
        """Log a hook field of the wrong type: key and type only, never the value."""
        logger.warning(
            "hook payload field %s has unexpected type %s", key, type(value).__name__
        )


__all__ = ["HookEnvelope"]

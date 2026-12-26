"""Which context a call opens with, and why: the session's, or none."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.hook_session_id import require_session_id
from punt_vox.daemon.hook_prompt_text import PromptText
from punt_vox.daemon.voice_call.session_block import SessionBlock
from punt_vox.daemon.voice_call.session_history import NO_HISTORY, SessionHistory

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.contracts import SessionSnapshots

__all__ = ["CallContext"]

logger = logging.getLogger(__name__)

_SHORT_ID_CHARS: Final = 8


@final
class CallContext:
    """The mode of one call: ``session``, or ``fresh:`` followed by the reason.

    A call never opens mid-thread on nothing, so every case that leaves the
    block out is a named reason the client and the log can both report.
    """

    __slots__ = ("_block", "_history", "_mode", "_session")
    _block: SessionBlock | None  # None: a fresh call.
    _history: SessionHistory
    _mode: str
    _session: str  # Empty when the request named no session.

    def __new__(
        cls,
        mode: str,
        block: SessionBlock | None,
        session: str,
        history: SessionHistory = NO_HISTORY,
    ) -> Self:
        """Bind the mode, its block, the session ID named and the history it reads."""
        self = super().__new__(cls)
        self._mode, self._block, self._session = mode, block, session
        self._history = history
        return self

    @classmethod
    def for_request(cls, msg: dict[str, object], sessions: SessionSnapshots) -> Self:
        """Decide the context of the call a ``call_start`` asks for.

        Raises:
            ValueError: When ``session_id`` is present and not a valid ID.
        """
        if "session_id" not in msg:
            return cls("fresh:no-session-id", None, "")
        session = require_session_id(msg["session_id"], "call_start")
        short = session[:_SHORT_ID_CHARS]
        try:
            snapshot = sessions.snapshot(session)
        except LookupError as exc:
            logger.info("Call opens fresh: %s", exc)
            return cls("fresh:no-context", None, session)
        exchanges = sessions.exchanges(session)
        block = SessionBlock.from_snapshot(snapshot, exchanges)
        held = (
            f"goal {_yes(PromptText(snapshot['goal']).words)}, "
            f"decision {_yes(snapshot['pending_decision'])}, "
            f"failure {_yes(snapshot['open_failure'])}, "
            f"exchanges {len(exchanges)}"
        )
        if block is None:
            logger.info("Call opens fresh: session %s holds nothing (%s)", short, held)
            return cls("fresh:no-goal", None, session)
        logger.info("Call context: session %s, %s", short, held)
        return cls(
            "session",
            block,
            session,
            SessionHistory(sessions, session, held_at_start=True),
        )

    @property
    def block(self) -> SessionBlock | None:
        """Return the session block, or None for a fresh call."""
        return self._block

    @property
    def history(self) -> SessionHistory:
        """Return the reader of the call's own session; empty when it has none."""
        return self._history

    @property
    def mode(self) -> str:
        """Return ``session`` or ``fresh:<reason>``."""
        return self._mode

    @property
    def log_fields(self) -> tuple[str, str]:
        """Return the mode and the session ID's first eight characters, or ``-``.

        The pair a log line names the context by; the full ID stays out of it.
        """
        return self._mode, self._session[:_SHORT_ID_CHARS] or "-"


def _yes(value: object) -> str:
    return "yes" if value else "no"

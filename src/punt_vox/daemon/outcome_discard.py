"""Remove a synthesis outcome's temporary audio file."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.escaped_error import EscapedError

if TYPE_CHECKING:
    import asyncio

    from punt_vox.daemon.synthesis_result import SynthesisOutcome

__all__ = ["OutcomeDiscard"]

logger = logging.getLogger(__name__)


@final
class OutcomeDiscard:
    """Delete an outcome's audio now, or once the worker still using it is done.

    The outcome is a value naming a temporary file the consumer owns; this
    class is the one place that file is removed. A failed delete is logged and
    never raised, so it cannot interrupt playback or recording.
    """

    __slots__ = ("_operation", "_outcome")
    _outcome: SynthesisOutcome
    _operation: str

    def __new__(
        cls, outcome: SynthesisOutcome, *, operation: str = "recording write"
    ) -> Self:
        """Create a discard for ``outcome``; ``operation`` names its worker in logs."""
        self = super().__new__(cls)
        self._outcome = outcome
        self._operation = operation
        return self

    def now(self) -> None:
        """Remove the audio file, logging (not raising) a failed delete."""
        path = self._outcome.path
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning(
                "Could not remove synthesized audio %s: %s", path, EscapedError(exc)
            )

    def __call__[T](self, work: asyncio.Future[T]) -> None:
        """Remove the audio once ``work`` is done, even if its caller cancelled."""
        self.now()
        if not work.cancelled() and (exc := work.exception()) is not None:
            logger.warning(
                "Abandoned %s failed: %s", self._operation, EscapedError(exc)
            )

    def __repr__(self) -> str:
        return f"OutcomeDiscard({self._outcome.path!s}, operation={self._operation!r})"

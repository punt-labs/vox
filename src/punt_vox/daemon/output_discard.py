"""Remove an abandoned synthesis's output file once its worker thread is done."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.escaped_error import EscapedError

if TYPE_CHECKING:
    import asyncio
    from pathlib import Path

    from punt_vox.core.types.provider_protocols import AudioResult

__all__ = ["OutputDiscard"]

logger = logging.getLogger(__name__)


@final
class OutputDiscard:
    """A done-callback that removes the output file after its writer finishes.

    A cancelled request cannot stop its worker thread, which may still write
    the file, so the file goes when the thread's future completes. The callback
    also retrieves the thread's exception, so a provider failure after the
    cancel is not reported as never retrieved, and logs it as an
    :class:`EscapedError`. The file goes whatever the log line does: the
    ``finally`` covers whatever logging lets escape.
    """

    __slots__ = ("_output_path",)
    _output_path: Path

    def __new__(cls, output_path: Path) -> Self:
        """Create an output discard."""
        self = super().__new__(cls)
        self._output_path = output_path
        return self

    def __call__(self, done: asyncio.Future[AudioResult]) -> None:
        """Log *done*'s failure, if any, then remove the output file."""
        try:
            if not done.cancelled() and (error := done.exception()) is not None:
                logger.debug("cancelled synthesis then failed: %s", EscapedError(error))
        finally:
            self._output_path.unlink(missing_ok=True)

    def __repr__(self) -> str:
        return f"OutputDiscard({self._output_path!s})"

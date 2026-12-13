"""``CallerInputError`` -- a ``mic`` tool's own check refused a caller's value."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, final

from fastmcp.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["CallerInputError"]


@final
class CallerInputError(ToolError):
    """A tool's own check refused a caller's value; the message is the caller's.

    A plain exception from a tool is logged by fastmcp with its traceback, and the
    last line of that traceback is the message, which here quotes the caller's
    value (an out-of-range setting, an unknown segment key). fastmcp logs a
    ``ToolError`` as a bare line naming the tool, with no message and no traceback,
    so the caller's value reaches the caller and stays out of vox.log. The message
    keeps fastmcp's own ``Error calling tool`` opening, so the caller reads exactly
    what an unexpected failure would have shown.
    """

    @classmethod
    @contextmanager
    def raised_for(cls, tool: str) -> Generator[None]:
        """Turn a ``ValueError`` raised inside the block into this error for *tool*."""
        try:
            yield
        except ValueError as exc:
            msg = f"Error calling tool {tool!r}: {exc}"
            raise cls(msg, log_level=logging.WARNING) from exc

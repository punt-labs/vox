"""The failure raised when voxd does not answer within the response deadline."""

from __future__ import annotations

from punt_vox.core.client_errors import VoxdProtocolError

__all__ = ["VoxdTimeoutError"]


class VoxdTimeoutError(VoxdProtocolError):
    """Raised when voxd did not answer within the response deadline.

    The request may or may not have been applied, so a caller may retry only
    an operation that is safe to repeat.
    """

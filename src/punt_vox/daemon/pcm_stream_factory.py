"""What opens a PCM output stream from a :class:`StreamSpec`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.pcm_device import OutputStream
    from punt_vox.daemon.pcm_stream_spec import StreamSpec

__all__ = ["OutputStreamFactory"]


class OutputStreamFactory(Protocol):
    """Open the output stream a :class:`StreamSpec` describes."""

    def __call__(self, spec: StreamSpec) -> OutputStream:
        """Return an unstarted stream."""
        ...

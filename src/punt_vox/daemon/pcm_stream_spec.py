"""What a device needs to open one PCM output stream."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.pcm_device import OutputCallback

__all__ = ["StreamSpec"]


@dataclass(frozen=True, slots=True)
class StreamSpec:
    """What a device needs to open a mono int16 output stream.

    The stream pulls audio through *callback*. *finished_callback* runs on the
    device thread once the stream stops, whether voxd stopped it, the device
    went away, or *callback* raised ``StreamCompleted`` and the device played
    its last block.
    """

    samplerate: int
    blocksize: int
    callback: OutputCallback
    finished_callback: Callable[[], None]

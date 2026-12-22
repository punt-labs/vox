"""What a caller asks of a raw input stream: its rate, its block size, its callback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from sounddevice import RawInputCallback

__all__ = ["InputRequest"]


@final
@dataclass(frozen=True, slots=True)
class InputRequest:
    """The stream settings one open of an input device is asked for.

    ``blocksize`` is in frames; ``0`` lets PortAudio choose. The callback runs
    on PortAudio's audio thread for every block.
    """

    samplerate: float
    blocksize: int
    callback: RawInputCallback

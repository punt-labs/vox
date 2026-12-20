"""Import ``sounddevice``; a missing package or library is an incomplete install.

voxd imports ``sounddevice`` lazily, inside the call that needs a device, so
a daemon whose install lacks it still starts and answers every other RPC.
The standard install always carries the package and (on Linux, through
install.sh) the PortAudio library, so their absence at that import is an
incomplete install, not a device condition. Every voxd import site wraps its
``from sounddevice import ...`` in :class:`SoundDeviceImport`, so the call,
the microphone probe and the output stream classify it the same way.

:class:`IncompleteInstallError` subclasses :class:`OSError` because every
caller already treats an :class:`OSError` as a refused device: the call
launcher releases the call ID on one and the call handler answers it as an
error frame. A PortAudio that loads but will not initialize raises its own
error, which this module does not touch: that is the host's device stack,
and the install is complete.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.install_incomplete import IncompleteInstall

if TYPE_CHECKING:
    from types import TracebackType

__all__ = ["IncompleteInstallError", "SoundDeviceImport"]

logger = logging.getLogger(__name__)


class IncompleteInstallError(OSError):
    """voxd's install lacks the sounddevice package or the PortAudio library."""


@final
class SoundDeviceImport:
    """Wrap ``from sounddevice import ...`` and classify its failure.

    ``sounddevice`` raises :class:`ImportError` when the package is absent and
    :class:`OSError` when it cannot load the PortAudio library; both become an
    :class:`IncompleteInstallError` naming the missing part. Only the import
    belongs inside the block: any other :class:`OSError` raised there would be
    misread as a missing library.
    """

    __slots__ = ()

    def __enter__(self) -> Self:
        """Enter the import block."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,  # None: the import succeeded.
        exc: BaseException | None,  # None: the import succeeded.
        tb: TracebackType | None,  # None: the import succeeded.
    ) -> None:
        """Re-raise a failed import as the incomplete install it is.

        The import's own error text rides in the message and the original
        exception stays chained as ``__cause__``, so a library that is present
        but fails to load (a missing dependency of PortAudio) is told apart
        from one that is absent. The conversion is logged at ERROR with the
        original traceback here, where every one is made, so vox.log records
        it whichever caller meets it: a refused call, a call already live,
        the microphone probe.

        Raises:
            IncompleteInstallError: When the import raised :class:`ImportError`
                (no sounddevice package) or :class:`OSError` (no PortAudio
                library).
        """
        del exc_type, tb
        if isinstance(exc, ImportError):
            missing = IncompleteInstall.sounddevice()
        elif isinstance(exc, OSError) and not isinstance(exc, IncompleteInstallError):
            missing = IncompleteInstall.portaudio()
        else:
            return
        error = IncompleteInstallError(missing.because(exc))
        logger.error("%s", error, exc_info=exc)
        raise error from exc

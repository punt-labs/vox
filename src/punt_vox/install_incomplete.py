"""The message for a vox install that lacks a part the installer provides.

The standard install (``install.sh``) installs every extra and system library
vox uses, so a missing piece -- the ``sounddevice`` package, the PortAudio
library, the ``voxd`` binary -- means the install is broken, and re-running
the installer is the repair. No message tells the user to install a part by
hand.
"""

from __future__ import annotations

from typing import Self, final

from punt_vox.client_errors import VoxdRejectionError

__all__ = ["IncompleteInstall", "VoxdIncompleteInstallError"]


class VoxdIncompleteInstallError(VoxdRejectionError):
    """Raised when voxd's error frame says its install lacks a part.

    The frame carries ``"incomplete_install": true``: the daemon is missing
    something the standard install provides (sounddevice, the PortAudio
    library), so the reason names the part and the repair, and a doctor row
    reports it as a failure rather than a device warning.
    """


@final
class IncompleteInstall:
    """A part of the standard install is missing; ``str()`` is the user's message."""

    __slots__ = ("_missing",)
    _missing: str

    def __new__(cls, missing: str) -> Self:
        """Name the *missing* part, phrased to follow "the ... is missing"."""
        self = super().__new__(cls)
        self._missing = missing
        return self

    @classmethod
    def sounddevice(cls) -> Self:
        """Return the message for ``import sounddevice`` raising ImportError."""
        return cls("the sounddevice package")

    @classmethod
    def portaudio(cls) -> Self:
        """Return the message for sounddevice failing to load PortAudio (OSError)."""
        return cls("the PortAudio library")

    def because(self, cause: BaseException) -> str:
        """Return the message with *cause*'s own text before the repair.

        A part can be present yet fail to load -- a PortAudio library whose
        dependency (``libasound``) is absent fails its dlopen -- and only the
        underlying error tells the two apart, so the doctor row and vox.log
        must carry it.
        """
        return self._message(f" ({cause})")

    def __str__(self) -> str:
        return self._message("")

    def _message(self, detail: str) -> str:
        return (
            f"the vox install is incomplete: {self._missing} is missing{detail}; "
            "re-run install.sh"
        )

    def __repr__(self) -> str:
        return f"IncompleteInstall({self._missing!r})"

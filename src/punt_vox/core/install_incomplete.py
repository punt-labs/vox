"""The message for a vox install that lacks a part the installer provides.

The standard install (``install.sh``) installs every extra and system library
vox uses, so a missing piece -- the ``sounddevice`` package, the PortAudio
library, the ``voxd`` binary -- means the install is broken, and re-running
the installer is the repair. No message tells the user to install a part by
hand.
"""

from __future__ import annotations

import re
from typing import ClassVar, Self, final

from punt_vox.core.client_errors import VoxdRejectionError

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

    __slots__ = ("_missing", "_module")
    _missing: str
    # The import name whose ModuleNotFoundError means the part is absent;
    # empty for a part that is not a Python module.
    _module: str
    # sounddevice's exact text when ctypes.util.find_library finds no PortAudio.
    _LIBRARY_NOT_FOUND: ClassVar[str] = "PortAudio library not found"
    # An absolute path; group 1 is its last component.
    _PATH: ClassVar[re.Pattern[str]] = re.compile(
        r"(?<![\w.])(?:/[^\s/:'\"]+)*/([^\s/:'\"]+)"
    )

    def __new__(cls, missing: str, module: str = "") -> Self:
        """Name the *missing* part, phrased to follow "the ... is missing".

        *module* is the part's import name, when it is a Python module.
        """
        self = super().__new__(cls)
        self._missing = missing
        self._module = module
        return self

    @classmethod
    def sounddevice(cls) -> Self:
        """Return the message for ``import sounddevice`` raising ImportError."""
        return cls("the sounddevice package", "sounddevice")

    @classmethod
    def portaudio(cls) -> Self:
        """Return the message for sounddevice failing to load PortAudio (OSError)."""
        return cls("the PortAudio library")

    def because(self, cause: BaseException) -> str:
        """Return the message with *cause*'s own text before the repair.

        A part can be present yet fail to load -- a PortAudio library whose
        dependency (``libasound``) is absent fails its dlopen -- and only the
        underlying error tells the two apart, so the message says "could not
        be loaded" for such a cause and carries its text. The text keeps file
        names but drops directories: the message crosses the wire to any
        client, and the full cause stays chained in voxd's log.
        """
        text = self._PATH.sub(r"\1", str(cause))
        state = "is missing" if self._absent(cause) else "could not be loaded"
        return self._message(self._missing, state, f" ({text})")

    def __str__(self) -> str:
        return self._message(self._missing, "is missing", "")

    def _absent(self, cause: BaseException) -> bool:
        """Return whether *cause* says the part itself is absent, not broken.

        A missing dependency of a present part reads much like a missing
        part: the dependency's ModuleNotFoundError names another module, and
        macOS's loader says "image not found" of PortAudio's own dependency.
        Only the part's own module name, or sounddevice's exact text for no
        PortAudio, means the part is absent.
        """
        if isinstance(cause, ImportError):
            return self._module_absent(cause, self._module)
        return str(cause) == self._LIBRARY_NOT_FOUND

    @staticmethod
    def _module_absent(cause: ImportError, module: str) -> bool:
        """Return whether *cause* is *module* itself not being found."""
        return isinstance(cause, ModuleNotFoundError) and cause.name == module

    @staticmethod
    def _message(missing: str, state: str, detail: str) -> str:
        """Return the message naming the *missing* part in *state*, then the repair."""
        return (
            f"the vox install is incomplete: {missing} {state}{detail}; "
            "re-run install.sh"
        )

    def __repr__(self) -> str:
        return f"IncompleteInstall({self._missing!r}, {self._module!r})"

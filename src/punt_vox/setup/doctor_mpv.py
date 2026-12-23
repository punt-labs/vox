"""Doctor sub-check for the ``mpv`` program-audio player.

``mpv`` plays the program audio tier (music, and later audiobooks and podcasts)
over its JSON IPC socket. It is a hard dependency with no fallback --
notifications keep the built-in ``afplay`` / ``say`` / ``espeak``, but program
audio needs ``mpv``, and the IPC contract (the command set, the ``end-file``
reasons, the per-file ``pause`` option) holds only at or above
``MPV_MIN_VERSION`` (docs/mpv-program-player.md §1).

The version-detection dance (subprocess call, parse ``mpv --version``, gate
against the pinned minimum) clustered enough logic to earn its own module;
``doctor.py`` was tracking well past the 300-line module_size threshold and this
class was one of its natural fault lines. The public :meth:`MpvCheck.run`
returns a :class:`~punt_vox.setup.doctor_result.CheckResult` the way every other
doctor sub-check does, so extraction is behaviour-preserving.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from typing import Self, final

from punt_vox.core.types.programs.mpv_version import MPV_MIN_VERSION
from punt_vox.setup.doctor_result import CheckResult

__all__ = ["MPV_HINTS", "MPV_MIN_STR", "MpvCheck"]


# The authoritative minimum mpv version is ``MPV_MIN_VERSION`` in
# ``punt_vox.core.types.programs.mpv_version``, shared with the daemon's mpv player;
# this module derives the display string from that single source of truth.
MPV_MIN_STR: str = ".".join(str(part) for part in MPV_MIN_VERSION)

# Per-platform install / upgrade hints. ``default`` covers any host not named.
MPV_HINTS: dict[str, str] = {
    "Darwin": "brew install mpv",
    "Linux": "sudo apt-get install mpv (or dnf/pacman)",
    "Windows": "see https://mpv.io/installation/",
    "default": "see https://mpv.io/installation/",
}


@final
class MpvCheck:
    """Verdict for an installed mpv: absent, unreadable, too old, or acceptable.

    The check holds the one thing it judges, the path ``mpv`` resolved to (or
    ``None`` when it is not installed), so every step reads the same binary.
    """

    __slots__ = ("_path",)
    _path: str | None  # None: mpv is not on PATH, which the verdict reports

    def __new__(cls, path: str | None) -> Self:
        """Create a check of the mpv at *path*, or of its absence."""
        self = super().__new__(cls)
        self._path = path
        return self

    @classmethod
    def located(cls) -> Self:
        """Return the check of whichever ``mpv`` is first on ``PATH``."""
        return cls(shutil.which("mpv"))

    def run(self) -> CheckResult:
        """Return the ``mpv`` verdict as a doctor :class:`CheckResult`."""
        hint = MPV_HINTS.get(platform.system(), MPV_HINTS["default"])
        if self._path is None:
            return CheckResult.fail(f"mpv: not found — {hint}")
        version = self._detect_version()
        if version is None:
            return CheckResult.fail(
                "mpv: present but version unreadable —"
                f" verify 'mpv --version' is >= {MPV_MIN_STR}"
            )
        detected = ".".join(str(part) for part in version)
        if version < MPV_MIN_VERSION:
            return CheckResult.fail(
                f"mpv {detected}: too old (needs >= {MPV_MIN_STR}) — {hint}"
            )
        return CheckResult.ok(f"mpv: present ({detected})")

    def _detect_version(self) -> tuple[int, int, int] | None:
        # ``None`` is the documented "cannot determine" outcome at this
        # subprocess boundary (mpv not installed, a broken binary, a timeout, or
        # unparseable output). The caller surfaces it as a failing check, so this
        # is absence-as-contract, not a value a caller must defensively treat as
        # success (PY-TS-14). The binary is the absolute path ``shutil.which``
        # resolved, mirroring the provider subprocess callers.
        if self._path is None:
            return None
        try:
            proc = subprocess.run(
                [self._path, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return self.parse_version(proc.stdout)

    @staticmethod
    def parse_version(output: str) -> tuple[int, int, int] | None:
        """Parse ``mpv <major>.<minor>[.<patch>]`` from ``mpv --version`` output.

        ``mpv`` prints ``mpv <major>.<minor>.<patch> Copyright ...`` on line
        one; some builds prefix a ``v`` or append ``-git-<hash>``. Returns
        ``None`` when no version token is present (absence-as-contract, see
        :meth:`_detect_version`).
        """
        match = re.search(r"\bmpv\s+v?(\d+)\.(\d+)(?:\.(\d+))?", output)
        if match is None:
            return None
        return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))

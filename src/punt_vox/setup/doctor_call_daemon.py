"""Doctor checks answered by the running daemon: its microphone and allowlist.

Both run inside voxd, not in the doctor process, because a call does: the
daemon's process is the one that needs the microphone grant and the one
that reads the worker allowlist. The doctor only frames the request and
turns the reply into a line.
"""

from __future__ import annotations

from pathlib import PurePath
from typing import Self, cast, final

from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
)
from punt_vox.core.install_incomplete import VoxdIncompleteInstallError
from punt_vox.core.types.mic import MicProbeReport
from punt_vox.setup.doctor_daemon_answer import DaemonAnswer
from punt_vox.setup.doctor_result import OK, WARN, CheckResult

__all__ = ["MicCaptureCheck", "WorkerReposCheck"]

_MAC_SILENCE_FIX = (
    "the daemon hears silence; grant the daemon's process the microphone in "
    "System Settings, Privacy & Security, Microphone, or run voxd from a "
    "terminal that holds the grant"
)
_SILENCE_FIX = (
    "the daemon captured silence: check the device and the audio server's "
    "permissions for voxd's user"
)


@final
class MicCaptureCheck:
    """Ask voxd to open its default input device for one second and listen."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create the microphone capture check."""
        return super().__new__(cls)

    def run(self) -> CheckResult:
        """Report signal, silence, no audio, an unopenable device, or no daemon.

        A daemon whose install lacks sounddevice or PortAudio fails the check:
        the standard install provides both, so their absence is a broken
        install, not a device condition to warn about.
        """
        answer = DaemonAnswer("mic", "probe", timeout=15)
        try:
            report = MicProbeReport.from_wire(answer.fetch())
        except VoxdIncompleteInstallError as exc:
            return CheckResult.fail(f"Microphone (voxd): {exc}")
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            return self._warn(answer.reason(exc))
        except ValueError as exc:
            return self._warn(str(exc))
        return self._row(report)

    def _row(self, report: MicProbeReport) -> CheckResult:
        """Return the row for a capture: signal passes, no audio or silence warns."""
        window = report.window
        heard = (
            f"{report.device}, {window.sample_rate_hz} Hz, peak {window.peak}"
            f" over {window.samples} samples"
        )
        if window.overflows:
            heard += f", {window.overflows} overflows, audio dropped"
        if not window.delivered:
            return self._warn(f"{heard} — the device delivered no audio in one second")
        if window.signal:
            return CheckResult.of(OK, f"Microphone (voxd): {heard}", required=False)
        return self._warn(f"{heard} — {self._silence_fix(report.platform)}")

    @staticmethod
    def _silence_fix(platform: str) -> str:
        """Return the silence advice for the daemon's *platform*, not the CLI's.

        The doctor may run on another machine than voxd; the device, and the
        grant that exists on macOS only, are where the daemon is.
        """
        return _MAC_SILENCE_FIX if platform == "darwin" else _SILENCE_FIX

    @staticmethod
    def _warn(reason: str) -> CheckResult:
        return CheckResult.of(WARN, f"Microphone (voxd): {reason}", required=False)


@final
class WorkerReposCheck:
    """Read the worker repository allowlist the daemon enforces."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create the worker repositories check."""
        return super().__new__(cls)

    def run(self) -> CheckResult:
        """Report the allowlisted repositories, or how to add one."""
        answer = DaemonAnswer("worker", "repos", timeout=10)
        try:
            repos = self._paths(answer.fetch())
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            return self._warn(answer.reason(exc))
        except ValueError as exc:
            return self._warn(str(exc))
        if not repos:
            return self._warn(
                "worker_repos is empty: no repository is allowlisted;"
                " run vox worker allow <path>"
            )
        names = ", ".join(PurePath(repo).name or repo for repo in repos)
        return CheckResult.of(
            OK,
            f"Worker repositories: {len(repos)} allowlisted ({names})",
            required=False,
        )

    @staticmethod
    def _paths(raw: object) -> tuple[str, ...]:
        """Narrow the wire reply to its path strings.

        Raises:
            ValueError: If the daemon answered anything but a list of strings.
        """
        if not isinstance(raw, list):
            raise ValueError("worker_repos reply is not a list of paths")
        # Wire boundary: JSON yields object until each item is narrowed here.
        items = cast("list[object]", raw)
        if not all(isinstance(item, str) for item in items):
            raise ValueError("worker_repos reply is not a list of paths")
        return tuple(str(item) for item in items)

    @staticmethod
    def _warn(reason: str) -> CheckResult:
        return CheckResult.of(WARN, f"Worker repositories: {reason}", required=False)

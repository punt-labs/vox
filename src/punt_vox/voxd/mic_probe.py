"""The ``mic_probe`` RPC: open the daemon's input device briefly and report.

``vox doctor`` runs in the user's shell, which usually holds a microphone
grant the launchd- or systemd-started daemon does not. Capturing in the
doctor process would therefore prove nothing about a call, which captures
inside voxd. So the probe runs here, in the daemon, and the doctor reads the
report over the wire.

The capture is a plain callable so the handler is tested with a fake and
only :class:`SoundDeviceCapture` ever touches hardware.
"""

from __future__ import annotations

import array
import asyncio
import logging
import sys
from collections.abc import Buffer, Callable
from typing import TYPE_CHECKING, Self, final

from punt_vox.install_incomplete import IncompleteInstall
from punt_vox.types_mic import MicProbeReport
from punt_vox.voxd.conversation_mode.portaudio import PortAudio
from punt_vox.voxd.conversation_mode.probe_backend import ProbeBackend
from punt_vox.voxd.types import MessageHandler
from punt_vox.voxd.wire_reply import WireReply

if TYPE_CHECKING:
    from sounddevice import CallbackFlags, PortAudioError
    from starlette.websockets import WebSocket

__all__ = ["MicProbeError", "MicProbeHandler", "SoundDeviceCapture"]

logger = logging.getLogger(__name__)

_PROBE_SECONDS = 1.0
_SAMPLE_RATE_HZ = 16_000

type MicCapture = Callable[[float], MicProbeReport]


class MicProbeError(RuntimeError):
    """The default input device could not be opened or read."""


class MicProbeIncompleteInstallError(MicProbeError):
    """voxd's install lacks sounddevice or the PortAudio library.

    The standard install provides both, so the handler marks the error frame
    ``incomplete_install`` and the doctor reports a failure, not a warning.
    """


@final
class SoundDeviceCapture:
    """The real capture: one second from the current default input device.

    The device comes from the call's capture backend, not from a bare
    ``query_devices``: the backend re-reads PortAudio's device table first,
    so the probe sees the microphone connected after voxd started, selects
    and opens the default input under one reservation, so the device the
    report names is the one captured from and a call's refresh cannot
    terminate PortAudio under the probe. Only the input is resolved: a host
    with no usable default output still probes its microphone. ``sounddevice``
    is imported inside the call, so a voxd whose install lacks it or PortAudio
    still starts and answers the probe with the missing part.
    """

    __slots__ = ("_backend",)
    _backend: ProbeBackend

    def __new__(cls, backend: ProbeBackend | None = None) -> Self:  # None: PortAudio
        """Capture through *backend*; voxd's shared PortAudio table by default."""
        self = super().__new__(cls)
        self._backend = PortAudio() if backend is None else backend
        return self

    def __call__(self, seconds: float) -> MicProbeReport:
        """Record *seconds* from the default input device and summarise it.

        Raises:
            MicProbeIncompleteInstallError: If sounddevice is absent or cannot
                load the PortAudio library.
            MicProbeError: If PortAudio will not initialize, the backend has
                no default input device or cannot describe it, or the device
                refuses the stream or will not release it.
        """
        portaudio_error, sleep = self._load_sounddevice()
        blocks: list[bytes] = []
        overflows = 0

        def _callback(
            indata: Buffer, _frames: int, _time: object, status: CallbackFlags
        ) -> None:
            nonlocal overflows
            if status.input_overflow:  # this callback ran late; audio was dropped
                overflows += 1
            blocks.append(bytes(indata))

        # The backend answers every refusal -- no default input, a name it
        # cannot decode, a device that will not open -- as one OSError.
        try:
            device, stream = self._backend.open_default_input(
                samplerate=float(_SAMPLE_RATE_HZ), blocksize=0, callback=_callback
            )
        except OSError as exc:
            raise MicProbeError(str(exc)) from exc
        # The close is the last PortAudio call; a failure there is the device's
        # error too, and must reach the doctor as one rather than as a dropped
        # connection from the router's catch-all.
        try:
            sleep(round(seconds * 1000))
        finally:
            try:
                stream.__exit__(None, None, None)
            except (OSError, portaudio_error) as exc:
                raise MicProbeError(
                    f"cannot release input device {device.name}: {exc}"
                ) from exc
        return self._summarise(device.name, b"".join(blocks), overflows)

    @staticmethod
    def _load_sounddevice() -> tuple[type[PortAudioError], Callable[[int], None]]:
        """Import sounddevice, returning its error class and its ``sleep``.

        Raises:
            MicProbeIncompleteInstallError: If sounddevice is absent or cannot
                load the PortAudio library.
            MicProbeError: If PortAudio loads but will not initialize.
        """
        # The import is a boundary. sounddevice raises OSError when it cannot
        # load the PortAudio library; once loaded, it initializes PortAudio
        # and raises its own PortAudioError (an Exception, not an OSError)
        # when that fails, before the class can be named here.
        try:
            from sounddevice import PortAudioError, sleep
        except ImportError as exc:
            msg = str(IncompleteInstall.sounddevice())
            raise MicProbeIncompleteInstallError(msg) from exc
        except OSError as exc:
            msg = str(IncompleteInstall.portaudio())
            raise MicProbeIncompleteInstallError(msg) from exc
        except Exception as exc:
            raise MicProbeError(f"PortAudio could not initialize: {exc}") from exc
        return PortAudioError, sleep

    @staticmethod
    def _summarise(device: str, raw: bytes, overflows: int) -> MicProbeReport:
        """Reduce the captured 16-bit mono PCM to the report's peak and count."""
        pcm = array.array("h")
        pcm.frombytes(raw)
        return MicProbeReport(
            device=device,
            sample_rate_hz=_SAMPLE_RATE_HZ,
            peak=max((abs(sample) for sample in pcm), default=0),
            samples=len(pcm),
            overflows=overflows,
            platform=sys.platform,  # where the device is, for the doctor's advice
        )


@final
class MicProbeHandler(MessageHandler):
    """Handle ``mic_probe``: capture one second off the loop and reply."""

    __slots__ = ("_capture",)
    _capture: MicCapture

    def __new__(cls, *, capture: MicCapture | None = None) -> Self:
        """Bind the capture; tests pass a fake, voxd the PortAudio one."""
        self = super().__new__(cls)
        self._capture = SoundDeviceCapture() if capture is None else capture
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Reply ``mic_result`` with the report, or ``error`` with the cause."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            report = await asyncio.to_thread(self._capture, _PROBE_SECONDS)
        except MicProbeIncompleteInstallError as exc:
            logger.error("mic probe failed: %s", exc)
            await reply.send(
                {"type": "error", "message": str(exc), "incomplete_install": True}
            )
            return
        except MicProbeError as exc:
            logger.warning("mic probe failed: %s", exc)
            await reply.send({"type": "error", "message": str(exc)})
            return
        # A probe that heard nothing is the condition the doctor warns about;
        # vox.log should show it at the same level without the doctor's output.
        level = logging.INFO if report.signal else logging.WARNING
        logger.log(
            level,
            "mic probe: device=%r peak=%d samples=%d overflows=%d",
            report.device,
            report.peak,
            report.samples,
            report.overflows,
        )
        await reply.send({"type": "mic_result", "result": report.to_wire()})

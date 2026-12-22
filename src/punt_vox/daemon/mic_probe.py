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

from punt_vox.core.types.capture import CaptureWindow
from punt_vox.core.types.mic import MicProbeReport
from punt_vox.daemon.conversation_mode.input_request import InputRequest
from punt_vox.daemon.conversation_mode.portaudio import PortAudio
from punt_vox.daemon.conversation_mode.probe_backend import ProbeBackend
from punt_vox.daemon.sounddevice_import import IncompleteInstallError, SoundDeviceImport
from punt_vox.daemon.types import MessageHandler
from punt_vox.daemon.wire_reply import WireReply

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
            IncompleteInstallError: If sounddevice is absent or cannot load
                the PortAudio library; the handler marks its frame
                ``incomplete_install`` so the doctor reports a failure.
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
                InputRequest(float(_SAMPLE_RATE_HZ), 0, _callback)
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
            IncompleteInstallError: If sounddevice is absent or cannot load
                the PortAudio library.
            MicProbeError: If PortAudio loads but will not initialize.
        """
        # The import is a boundary. Once the library loads, sounddevice
        # initializes PortAudio and raises its own PortAudioError (an
        # Exception, not an OSError) when that fails, before the class can be
        # named here: the host's device stack, not a missing part.
        try:
            with SoundDeviceImport():
                from sounddevice import PortAudioError, sleep
        except IncompleteInstallError:
            raise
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
            platform=sys.platform,  # where the device is, for the doctor's advice
            window=CaptureWindow(
                sample_rate_hz=_SAMPLE_RATE_HZ,
                peak=max((abs(sample) for sample in pcm), default=0),
                samples=len(pcm),
                overflows=overflows,
            ),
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
        except IncompleteInstallError as exc:
            await reply.refuse(exc)
            return
        except MicProbeError as exc:
            logger.warning("mic probe failed: %s", exc)
            await reply.send({"type": "error", "message": str(exc)})
            return
        # A probe that heard nothing is the condition the doctor warns about;
        # vox.log should show it at the same level without the doctor's output.
        window = report.window
        level = logging.INFO if window.signal else logging.WARNING
        logger.log(
            level,
            "mic probe: device=%r peak=%d samples=%d overflows=%d",
            report.device,
            window.peak,
            window.samples,
            window.overflows,
        )
        await reply.send({"type": "mic_result", "result": report.to_wire()})

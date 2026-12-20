"""Live caller audio for a voice call: the microphone, watched for silence."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.voice_call.capture_probe import CaptureProbe

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from punt_vox.daemon.conversation_mode.mic_audio_source import MicAudioSource
    from punt_vox.daemon.conversation_mode.mic_capture import MicCapture
    from punt_vox.daemon.voice_call.echo_control import EchoControl

__all__ = ["MicInput"]

_DECLARATIONS: Final[dict[str, EchoControl]] = {"headset": "headset", "aec": "aec"}


@final
class MicInput:
    """Hold the microphone from :meth:`open` until :meth:`close`.

    The device is opened before the agent is dialled so a microphone that
    cannot open refuses the call outright, instead of failing a call the
    caller was already told is live.
    """

    __slots__ = ("_capture", "_echo_control", "_source")
    _source: MicAudioSource
    _echo_control: EchoControl  # What the request declared.
    _capture: MicCapture | None  # None until open(), and again after close().

    def __new__(cls, source: MicAudioSource, echo_control: EchoControl) -> Self:
        """Bind the microphone source and the echo protection the caller declared."""
        self = super().__new__(cls)
        self._source, self._echo_control, self._capture = source, echo_control, None
        return self

    @staticmethod
    def echo_label(value: object) -> str:
        """Name a request's echo declaration for the log.

        An absent one is "none", a stray one "other": the log never carries
        what a request made up.
        """
        if value is None:
            return "none"
        declared = MicInput._declared(value)
        return "other" if declared is None else declared

    # None is the contract: the request declared no echo protection we know.
    @staticmethod
    def _declared(value: object) -> EchoControl | None:
        """Narrow a request's raw declaration, the one place a stray one is caught."""
        return _DECLARATIONS.get(value) if isinstance(value, str) else None

    @classmethod
    def from_wire(cls, msg: dict[str, object], source: MicAudioSource) -> Self:
        """Accept a live call only when the request declares echo protection.

        Raises:
            ValueError: When the request declares neither a headset nor AEC.
        """
        control = cls._declared(msg.get("echo_control"))
        if control is None:
            raise ValueError(
                "Live calls require echo protection: wear a headset and use "
                "'vox call --headset', or configure system echo cancellation "
                "and use 'vox call --aec'"
            )
        return cls(source, control)

    @property
    def is_microphone(self) -> bool:
        """Return whether the microphone can hear the agent's speaker.

        A declared headset keeps the speaker's sound out of the microphone;
        with system echo cancellation some may still get through.
        """
        return self._echo_control != "headset"

    def open(self) -> None:
        """Query the device and start capturing; the device is now held.

        Raises:
            OSError: When there is no default input device or it refuses
                the stream.
        """
        self._capture = self._source.open()

    def chunks(self) -> AsyncIterator[bytes]:
        """Yield each captured block's PCM, failing a capture that stays silent.

        Raises:
            ValueError: When the capture was never opened, or the first
                seconds hold only zero samples.
        """
        if self._capture is None:
            raise ValueError("the microphone is not open")
        return CaptureProbe(self._echo_control).watch(self._capture.chunks())

    def close(self) -> None:
        """Release the device; a never-opened input has nothing to release."""
        if self._capture is not None:
            self._capture.close()
            self._capture = None

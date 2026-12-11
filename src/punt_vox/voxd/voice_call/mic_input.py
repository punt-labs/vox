"""Live caller audio for a voice call: the microphone, watched for silence."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.voxd.voice_call.capture_probe import CaptureProbe

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from punt_vox.voxd.conversation_mode.mic_audio_source import MicAudioSource
    from punt_vox.voxd.conversation_mode.mic_capture import MicCapture

__all__ = ["MicInput"]


@final
class MicInput:
    """Hold the microphone from :meth:`open` until :meth:`close`.

    The device is opened before the agent is dialled so a microphone that
    cannot open refuses the call outright, instead of failing a call the
    caller was already told is live.
    """

    __slots__ = ("_capture", "_echo_control", "_source")
    _source: MicAudioSource
    _echo_control: str  # What the request declared: "headset" or "aec".
    _capture: MicCapture | None  # None until open(), and again after close().
    # The echo declarations a live call accepts: the caller wears a headset,
    # or the system cancels the speaker's echo before it reaches the mic.
    ECHO_CONTROL: ClassVar[frozenset[str]] = frozenset({"headset", "aec"})

    def __new__(cls, source: MicAudioSource, echo_control: str) -> Self:
        """Bind the microphone source and the echo protection the caller declared."""
        self = super().__new__(cls)
        self._source, self._echo_control, self._capture = source, echo_control, None
        return self

    @classmethod
    def echo_label(cls, value: object) -> str:
        """Name a request's echo declaration for the log; a stray one is "other"."""
        accepted = cls.ECHO_CONTROL | {"none"}
        return value if isinstance(value, str) and value in accepted else "other"

    @classmethod
    def from_wire(cls, msg: dict[str, object], source: MicAudioSource) -> Self:
        """Accept a live call only when the request declares echo protection.

        Raises:
            ValueError: When the request declares neither a headset nor AEC.
        """
        echo_control = msg.get("echo_control")
        if not isinstance(echo_control, str) or echo_control not in cls.ECHO_CONTROL:
            raise ValueError(
                "Live calls require echo protection: wear a headset and use "
                "'vox call --headset', or configure system echo cancellation "
                "and use 'vox call --aec'"
            )
        return cls(source, echo_control)

    is_microphone = True  # the microphone hears whatever the speaker plays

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

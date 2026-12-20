"""Start fields for a scripted or live voice call."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

import typer

if TYPE_CHECKING:
    from punt_vox.cli.commands.voice_call_brief import VoiceCallBrief
    from punt_vox.cli.commands.voice_call_script import VoiceCallScript


type EchoControl = Literal["headset", "aec"]


@final
class VoiceCallOptions:
    """A recording to play or the caller's declaration of echo protection."""

    __slots__ = ("_brief", "_echo_control", "_max_duration", "_script")
    _script: VoiceCallScript | None  # None: a live call from the microphone.
    _echo_control: EchoControl | None
    _brief: VoiceCallBrief | None
    _max_duration: float | None  # None: the call has no time limit.

    def __new__(
        cls,
        script: VoiceCallScript | None,
        echo_control: EchoControl | None,
        brief: VoiceCallBrief | None = None,
        max_duration: float | None = None,
    ) -> Self:
        """Reject echo declarations for prerecorded input and a limit of no time."""
        cls.admit_input(scripted=script is not None, echo_control=echo_control)
        if max_duration is not None and max_duration <= 0:
            raise typer.BadParameter("--max-duration must be above 0 seconds")
        self = super().__new__(cls)
        self._script, self._echo_control, self._brief = script, echo_control, brief
        self._max_duration = max_duration
        return self

    @staticmethod
    def admit_input(*, scripted: bool, echo_control: EchoControl | None) -> None:
        """Refuse an echo declaration for a call that plays a recording.

        Raises:
            typer.BadParameter: When *scripted* and *echo_control* is set.
        """
        if scripted and echo_control is not None:
            raise typer.BadParameter("--headset/--aec apply only to live calls")

    def limited(self, max_duration: float | None) -> Self:
        """Return these options with voxd ending the call after *max_duration* s.

        Raises:
            typer.BadParameter: When *max_duration* is not above 0.
        """
        return type(self)(self._script, self._echo_control, self._brief, max_duration)

    def wire(self) -> dict[str, object]:
        """Serialize the call start fields."""
        fields: dict[str, object] = {}
        if self._script is not None:
            fields["script"] = self._script.wire()
        elif self._echo_control:
            fields["echo_control"] = self._echo_control
        if self._brief is not None:
            fields["brief"] = self._brief.wire()
        if self._max_duration is not None:
            fields["max_duration"] = self._max_duration
        return fields

    def notice(self) -> str:
        """Return what the session should see about the call's start; may be empty."""
        return "" if self._brief is None else self._brief.notice()

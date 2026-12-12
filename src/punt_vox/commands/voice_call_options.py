"""Start fields for a scripted or live voice call."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

import typer

from punt_vox.commands.voice_call_brief import VoiceCallBrief
from punt_vox.commands.voice_call_script import VoiceCallScript

if TYPE_CHECKING:
    from pathlib import Path


type EchoControl = Literal["headset", "aec"]


@final
class VoiceCallOptions:
    """A recording to play or the caller's declaration of echo protection."""

    __slots__ = ("_brief", "_echo_control", "_max_duration", "_script")
    _script: Path | None
    _echo_control: EchoControl | None
    _brief: VoiceCallBrief | None
    _max_duration: float | None  # None: the call has no time limit.

    def __new__(
        cls,
        script: Path | None,
        echo_control: EchoControl | None,
        brief: VoiceCallBrief | None = None,
        max_duration: float | None = None,
    ) -> Self:
        """Reject echo declarations for prerecorded input and a limit of no time."""
        if script is not None and echo_control is not None:
            raise typer.BadParameter("--headset/--aec apply only to live calls")
        if max_duration is not None and max_duration <= 0:
            raise typer.BadParameter("--max-duration must be above 0 seconds")
        self = super().__new__(cls)
        self._script, self._echo_control, self._brief = script, echo_control, brief
        self._max_duration = max_duration
        return self

    @classmethod
    def from_flags(
        cls,
        script: Path | None,
        *,
        headset: bool,
        aec: bool,
        brief: Path | None = None,
        no_brief: bool = False,
    ) -> Self:
        """Validate the CLI input choice, and read the brief, before dialing."""
        if headset and aec:
            raise typer.BadParameter("--headset and --aec are mutually exclusive")
        if brief is not None and no_brief:
            raise typer.BadParameter("--brief and --no-brief are mutually exclusive")
        echo_control: EchoControl | None = (
            "headset" if headset else "aec" if aec else None
        )
        return cls(
            script,
            echo_control,
            None if brief is None else VoiceCallBrief.read(brief),
        )

    def limited(self, max_duration: float | None) -> Self:
        """Return these options with voxd ending the call after *max_duration* s.

        Raises:
            typer.BadParameter: When *max_duration* is not above 0.
        """
        return type(self)(self._script, self._echo_control, self._brief, max_duration)

    def wire(self) -> dict[str, object]:
        """Load the script if supplied and serialize the call start fields."""
        fields: dict[str, object] = {}
        if self._script is not None:
            fields["script"] = VoiceCallScript.read(self._script).wire()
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

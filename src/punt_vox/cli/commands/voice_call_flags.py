"""Turn the bare ``vox call`` flags into the call's start options."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.cli.commands.voice_call_brief import VoiceCallBrief
from punt_vox.cli.commands.voice_call_options import VoiceCallOptions
from punt_vox.cli.commands.voice_call_script import VoiceCallScript

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.cli.commands.option_files import OptionFiles
    from punt_vox.cli.commands.voice_call_options import EchoControl

__all__ = ["VoiceCallFlags"]


@final
class VoiceCallFlags:
    """Validates the flag combinations, then reads the files the flags name.

    Both files are read before dialing, so a bad brief or script is a usage
    error and never a call that fails after it connects.
    """

    __slots__ = ("_files",)
    _files: OptionFiles

    def __new__(cls, files: OptionFiles) -> Self:
        """Read option files through *files*."""
        self = super().__new__(cls)
        self._files = files
        return self

    def options(
        self,
        script: Path | None,
        *,
        headset: bool,
        aec: bool,
        brief: Path | None = None,
        no_brief: bool = False,
    ) -> VoiceCallOptions:
        """Return the start options for these flags.

        Raises:
            typer.BadParameter: For a conflicting flag pair, or a file that
                cannot be read or parsed.
        """
        if headset and aec:
            raise typer.BadParameter("--headset and --aec are mutually exclusive")
        if brief is not None and no_brief:
            raise typer.BadParameter("--brief and --no-brief are mutually exclusive")
        echo_control: EchoControl | None = (
            "headset" if headset else "aec" if aec else None
        )
        VoiceCallOptions.admit_input(
            scripted=script is not None, echo_control=echo_control
        )
        return VoiceCallOptions(
            None if script is None else VoiceCallScript.read(script, self._files),
            echo_control,
            None if brief is None else VoiceCallBrief.read(brief, self._files),
        )

"""Read a ``vox call --brief`` file into the ``brief`` object of ``call_start``."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Self, cast, final

import typer

from punt_vox.cli.commands.voice_call_brief_access import BriefAccess

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.cli.commands.option_files import OptionFiles

__all__ = ["VoiceCallBrief"]


@final
class VoiceCallBrief:
    """The coding session's brief: JSON read from a file, or from stdin for ``-``.

    The call sends the content, never the path, because voxd can be on another
    machine. voxd owns every limit and the credential screen; this reader only
    checks that the text is a JSON object.
    """

    __slots__ = ("_wire",)
    _wire: dict[str, object]

    def __new__(cls, wire: dict[str, object]) -> Self:
        """Hold an already-parsed brief."""
        self = super().__new__(cls)
        self._wire = wire
        return self

    @classmethod
    def read(cls, source: Path, files: OptionFiles) -> Self:
        """Parse the brief at *source* (opened by *files*), or stdin for ``-``.

        Raises:
            typer.BadParameter: If the text is unreadable, empty, not JSON, or
                not a JSON object.
        """
        if str(source) == "-":
            text = sys.stdin.read()
        else:
            BriefAccess(source).require_private()
            text = files(source, "--brief").text()
        if not text.strip():
            raise typer.BadParameter("the brief is empty", param_hint="--brief")
        try:
            parsed: object = json.loads(text)
        except json.JSONDecodeError as exc:
            raise typer.BadParameter(
                f"the brief is not valid JSON: {exc.msg} (line {exc.lineno})",
                param_hint="--brief",
            ) from None
        if not isinstance(parsed, dict):
            raise typer.BadParameter(
                "the brief must be a JSON object", param_hint="--brief"
            )
        return cls(cast("dict[str, object]", parsed))

    def wire(self) -> dict[str, object]:
        """Return the ``brief`` field ``call_start`` sends to voxd."""
        return self._wire

    def notice(self) -> str:
        """Return the line that records in the session what left the machine."""
        size = len(json.dumps(self._wire, separators=(",", ":")).encode())
        questions = self._wire.get("questions")
        count = (
            len(cast("list[object]", questions)) if isinstance(questions, list) else 0
        )
        noun = "question" if count == 1 else "questions"
        return f"brief: {size:,} bytes, {count} {noun} sent to the call agent"

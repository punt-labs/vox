"""Silent stand-ins for the programs that play speech or a chime."""

from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path
from typing import Self, final

__all__ = ["SilentPlayers"]

_CHIME_PLAYERS = ("ffplay", "afplay")
_SPEECH_PLAYERS = ("say", "espeak-ng", "espeak")
# Notes the call and plays nothing. The voice list lets speech get as far as a player.
_STAND_IN = """#!/bin/sh
echo "${{0##*/}} $*" >> {calls}
if [ "$*" = --voices ]; then
    echo "Pty Language       Age/Gender VoiceName"
    echo " 5  en              --/M      English"
fi
"""


@final
class SilentPlayers:
    """A folder of stand-ins to put first on a daemon's ``PATH``."""

    __slots__ = ("_calls_file", "_folder")
    _folder: Path
    _calls_file: Path

    def __new__(cls, home: Path) -> Self:
        """Write the stand-ins to ``home/bin``, and their calls beside it."""
        self = super().__new__(cls)
        self._folder = home / "bin"
        self._folder.mkdir()
        self._calls_file = home / "player-calls"
        stand_in = _STAND_IN.format(calls=shlex.quote(str(self._calls_file)))
        # voxd takes a speech program on PATH for a usable provider, so a stand-in for
        # one that is not installed (say on Linux) would change which voice it picks.
        for name in (*_CHIME_PLAYERS, *filter(shutil.which, _SPEECH_PLAYERS)):
            self.add(name, stand_in)
        return self

    def add(self, name: str, script: str) -> None:
        """Put one more program in the folder."""
        program = self._folder / name
        program.write_text(script)
        program.chmod(0o755)

    @property
    def path(self) -> str:
        """The ``PATH`` that finds these programs before the installed ones."""
        return f"{self._folder}{os.pathsep}{os.environ['PATH']}"

    @property
    def calls(self) -> list[str]:
        """Each call of a stand-in: its name, then its arguments."""
        calls = self._calls_file
        return calls.read_text().splitlines() if calls.exists() else []

    @property
    def espeak_texts(self) -> list[str]:
        """Each text espeak was asked to speak, which follows ``--`` in its call."""
        spoken = [call.partition(" -- ") for call in self.calls]
        return [text for _, separator, text in spoken if separator]

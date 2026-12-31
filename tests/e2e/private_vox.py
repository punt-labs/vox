"""The installed ``vox`` and ``voxd`` in a home of their own, playing in silence.

The daemon runs on a free port with a temporary home, so the user's own daemon,
music and settings are never touched. Its ``PATH`` starts with a folder that holds
a wrapper for ``mpv``, which runs the real one with the null audio device, and a
silent stand-in for each installed program that plays speech or a chime. A phone
call is not silenced: it opens the audio device without a program, so no test here
may place one.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Self, cast, final

import pytest

from punt_vox.core.dirs import DEFAULT_CONFIG_DIR

__all__ = ["PrivateVox", "write_tone"]

_TIMEOUT = 60.0
_POLL_S = 0.1
_LOG_LINES = 40
_NO_EXTRA: Mapping[str, str] = MappingProxyType({})
_PLAYERS = ("ffplay", "afplay", "say", "espeak-ng", "espeak")
# Notes the call and plays nothing. The voice list lets speech get as far as a player.
_STAND_IN = """#!/bin/sh
echo "${{0##*/}} $*" >> {calls}
if [ "$*" = --voices ]; then
    echo "Pty Language       Age/Gender VoiceName"
    echo " 5  en              --/M      English"
fi
"""


def _binary(name: str) -> str:
    """Return the path of a program these tests cannot do without."""
    path = shutil.which(name)
    if path is None:
        pytest.fail(f"the playback tests need {name} on PATH")
    return path


def write_tone(path: Path, pitch: int, seconds: float, *options: str) -> None:
    """Write a sine tone to ``path``, with any more ``options`` for ffmpeg."""
    sound = f"sine=frequency={pitch}:duration={seconds}"
    subprocess.run(
        [
            *(_binary("ffmpeg"), "-loglevel", "error"),
            *("-f", "lavfi", "-i", sound),
            *options,
            str(path),
        ],
        check=True,
        timeout=_TIMEOUT,
    )


@final
class PrivateVox:
    """One private daemon, and the installed command line that talks to it."""

    __slots__ = ("_binary", "_daemon", "_env", "_home")
    _binary: Path
    _home: Path
    _env: dict[str, str]
    # None while no daemon runs: before ``start`` and after ``stop``.
    _daemon: subprocess.Popen[bytes] | None

    def __new__(
        cls, binary: Path, home: Path, extra: Mapping[str, str] = _NO_EXTRA
    ) -> Self:
        """Prepare ``home``; ``extra`` is added to the environment."""
        self = super().__new__(cls)
        self._binary = binary
        self._home = home
        self._daemon = None
        tools = home / "bin"
        tools.mkdir()
        stand_in = _STAND_IN.format(calls=shlex.quote(str(self._calls_file)))
        # voxd takes a program on PATH for a usable provider, so a stand-in for one
        # that is not installed (say on Linux) would change which voice it picks.
        installed = filter(shutil.which, _PLAYERS)
        scripts: dict[str, str] = dict.fromkeys(installed, stand_in)
        scripts["mpv"] = f'#!/bin/sh\nexec "{_binary("mpv")}" "$@" --ao=null\n'
        for name, script in scripts.items():
            tool = tools / name
            tool.write_text(script)
            tool.chmod(0o755)
        self._env = {
            "HOME": str(home),
            "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
            "AWS_EC2_METADATA_DISABLED": "true",
            **extra,
        }
        for key in ("COVERAGE_PROCESS_START", "COVERAGE_FILE"):
            if key in os.environ:
                self._env[key] = os.environ[key]
        return self

    @classmethod
    @contextmanager
    def temporary(
        cls, binary: Path, extra: Mapping[str, str] = _NO_EXTRA
    ) -> Generator[Self]:
        """Yield a vox whose home and daemon are gone at the end."""
        # A Unix socket path holds about 100 bytes, so the home must be short.
        with tempfile.TemporaryDirectory(prefix="vox-", dir="/tmp") as home:
            private = cls(binary, Path(home), extra)
            try:
                yield private
            finally:
                private.stop()

    @property
    def env(self) -> dict[str, str]:
        """The environment that reaches this daemon and no other."""
        return dict(self._env)

    @property
    def home(self) -> Path:
        return self._home

    @property
    def port(self) -> int:
        """The port the running daemon listens on."""
        return int(self._port_file.read_text())

    @property
    def player_calls(self) -> list[str]:
        """Each call of a stand-in for a player: its name, then its arguments."""
        calls = self._calls_file
        return calls.read_text().splitlines() if calls.exists() else []

    @property
    def _calls_file(self) -> Path:
        return self._home / "player-calls"

    @property
    def _log_file(self) -> Path:
        return self._home / DEFAULT_CONFIG_DIR / "logs" / "vox.log"

    @property
    def _port_file(self) -> Path:
        return self._home / DEFAULT_CONFIG_DIR / "run" / "serve.port"

    def album(self, name: str, tracks: int, seconds: float) -> None:
        """Put a folder of tones in the music directory, one MP3 per track.

        Each is titled with its pitch: ``220 Hz``, ``440 Hz`` and so on.
        """
        folder = self._home / "Music" / "vox" / name
        folder.mkdir(parents=True)
        for number in range(1, tracks + 1):
            pitch = 220 * number
            write_tone(
                folder / f"{number:02}.mp3",
                pitch,
                seconds,
                *("-metadata", f"track={number}"),
                *("-metadata", f"title={pitch} Hz"),
            )

    def start(self) -> None:
        """Start the daemon and wait until it listens and lists every album."""
        port = self._port_file
        port.unlink(missing_ok=True)
        self._daemon = subprocess.Popen(
            [self._binary.with_name("voxd"), "--port", "0"],
            cwd=self._home,
            env=self._env,
        )
        self.wait_for(port.exists, "voxd to bind a port")
        # The daemon reads the music directory after it starts to listen.
        folders = sum(1 for _ in (self._home / "Music" / "vox").glob("*/"))
        self.wait_for(lambda: self._albums() == folders, "voxd to list the albums")

    def stop(self) -> None:
        """Stop the daemon started here, if one runs."""
        if self._daemon is None:
            return
        self._daemon.terminate()
        try:
            self._daemon.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._daemon.kill()
            self._daemon.wait(timeout=_TIMEOUT)
        self._daemon = None

    def run(self, *words: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        """Run ``vox music`` with ``words`` and return what it printed."""
        return self.command("music", *words, stdin=stdin)

    def command(
        self, *words: str, stdin: str = "", extra: Mapping[str, str] = _NO_EXTRA
    ) -> subprocess.CompletedProcess[str]:
        """Run ``vox`` with ``words``; ``extra`` is added to its environment only."""
        return subprocess.run(
            [str(self._binary), *words],
            cwd=self._home,
            env=self._env | dict(extra),
            input=stdin,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
            check=False,
        )

    def music(self, *words: str, stdin: str = "") -> dict[str, object]:
        """Run ``vox music`` with ``words`` and return its JSON reply."""
        done = self.run(*words, "--json", stdin=stdin)
        assert done.returncode == 0, done.stdout + done.stderr
        return cast("dict[str, object]", json.loads(done.stdout))

    def program(self) -> dict[str, object]:
        """Return what ``vox music status`` says is playing."""
        return cast("dict[str, object]", self.music("status")["program"])

    def track(self) -> int | None:
        """Return the number of the playing track, or None when nothing plays."""
        now = cast("dict[str, int] | None", self.program()["now_playing"])
        return None if now is None else now["index"]

    def elapsed(self) -> float:
        """Return the seconds played of the track, or -1 while none is known."""
        position = cast("dict[str, int] | None", self.program().get("position"))
        return -1.0 if position is None else position["elapsed_ms"] / 1000

    def _albums(self) -> int:
        """Return how many albums the daemon lists."""
        return len(cast("list[object]", self.music("list")["programs"]))

    def play(self, album: str) -> None:
        """Play an album and wait until its sound has begun."""
        assert self.music("play", album)["applied"] is True
        self.wait_for(lambda: self.elapsed() > 0, f"{album} to begin")

    def silence(self) -> None:
        """Stop what plays and put every music setting back to its default."""
        program = self.program()
        if program["mode"] != "off":
            self.music("stop")
            self.wait_for(lambda: self.program()["mode"] == "off", "the silence")
        if program["settings"] != {"shuffle": False, "repeat": False, "speed": 1.0}:
            self.music("shuffle", "off")
            self.music("repeat", "off")
            self.music("speed", "1")

    def wait_for(self, ready: Callable[[], bool], what: str) -> None:
        """Wait until ``ready`` answers true; fail naming ``what`` if it never does."""
        deadline = time.monotonic() + _TIMEOUT
        while not ready():
            if self._daemon is not None and self._daemon.poll() is not None:
                pytest.fail(
                    f"voxd exited while the test waited for {what}\n{self.log_tail()}"
                )
            if time.monotonic() > deadline:
                pytest.fail(f"timed out waiting for {what}\n{self.log_tail()}")
            time.sleep(_POLL_S)

    def log(self) -> str:
        """Return the log that the daemon and its clients share, or that none is."""
        log = self._log_file
        if not log.exists():
            return f"voxd wrote no log at {log}"
        return log.read_text(encoding="utf-8", errors="replace")

    def log_tail(self) -> str:
        """Return the end of the log, which goes away with the home."""
        if not self._log_file.exists():
            return self.log()
        return "\n".join(
            ["the end of vox.log:", *self.log().splitlines()[-_LOG_LINES:]]
        )

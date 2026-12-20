"""A live voice call keeps hook chimes and other speech out of the room.

A real voxd runs a scripted call against the fake agent. While the agent's
reply is playing, a client asks the daemon for a chime and for speech. Both
must be dropped, the daemon must say so in its log, and neither may reach the
playback path.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from punt_vox import VoxError
from punt_vox.client.play_result import PlayResult
from punt_vox.client.results import SynthesizeResult
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.types.synthesis import SynthesisSpec

from .steps import (
    HangUp,
    SendAgentResponse,
    SendAudio,
    SendUserTranscript,
    WaitForLogLine,
)
from .test_call_e2e import (
    _AGENT_ENDS_STEPS,
    _AGENT_PCM,
    _PLAYBACK_STARTED,
    _daemon_log,
    _log_contains,
    _log_path,
    _run_call,
    _script,
    _vox,
)

if TYPE_CHECKING:
    from .steps import Step

pytestmark = pytest.mark.call_e2e

_PLAYBACK_WAIT_S = 30.0
_REPLY_WAIT_S = 10.0
_DROPPED_CHIME = "Dropped chime done"
_DROPPED_SPEECH = "Dropped speech"


def _held_open_steps(log: Path) -> tuple[Step, ...]:
    """Play a reply, then hold the call open until both drops are logged.

    The agent hangs up only after the daemon has logged both requests as
    dropped, so each request provably arrived while the call was live.
    """
    return (
        SendUserTranscript("please add a greeting"),
        SendAgentResponse("Starting a worker on that now.", 1),
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        WaitForLogLine(log, _DROPPED_CHIME),
        WaitForLogLine(log, _DROPPED_SPEECH),
        HangUp(),
    )


def _ask_mid_call(
    env: dict[str, str],
) -> tuple[list[BaseException], list[PlayResult | SynthesizeResult]]:
    """Request a chime and speech once the agent's reply is playing.

    Returns what the daemon refused with (empty when both requests were
    answered) and what it answered. The requests are bounded so a daemon that
    queues them behind the call fails here instead of hanging the test.
    """
    failures: list[BaseException] = []
    answers: list[PlayResult | SynthesizeResult] = []
    if not _log_contains(_log_path(env), _PLAYBACK_STARTED, timeout_s=_PLAYBACK_WAIT_S):
        return [TimeoutError("the call's reply never started playing")], answers
    vox = VoxClientSync()
    for ask in (
        lambda: vox.chime("done"),
        lambda: vox.synthesize(
            "build finished", SynthesisSpec(provider="espeak"), timeout=_REPLY_WAIT_S
        ),
    ):
        try:
            answers.append(ask())
        except (VoxError, TimeoutError) as exc:  # What the daemon answered.
            failures.append(exc)
    return failures, answers


def test_a_chime_and_speech_requested_mid_call_are_dropped_and_logged(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    """Neither a chime nor speech reaches playback while the call is live."""

    async def scenario() -> tuple[
        list[BaseException], list[PlayResult | SynthesizeResult]
    ]:
        _, asked = await asyncio.gather(
            _run_call(
                voxd_env, _script(tmp_path), _held_open_steps(_log_path(voxd_env))
            ),
            asyncio.to_thread(_ask_mid_call, voxd_env),
        )
        return asked

    failures, answers = asyncio.run(scenario())

    daemon_log = _daemon_log(voxd_env)
    assert failures == []
    assert [answer.dropped for answer in answers] == ["voice_call", "voice_call"]
    assert _DROPPED_CHIME in daemon_log
    assert _DROPPED_SPEECH in daemon_log
    assert "played chime" not in daemon_log
    assert "Synthesize: id=" not in daemon_log
    assert daemon_log.count(_PLAYBACK_STARTED) == 1


_SPEECH_SPEC = SynthesisSpec(provider="espeak")
_DIRECT_PLAY = "espeak direct-play:"
_ADMITTED = "Synthesize: id="
_DROPPED_DIRECT_PLAY = "Dropped speech direct play"
_HOLD = "hold"  # An espeak that runs until the test releases it.
_HOLD_LIMIT_S = 60.0


def _fake_espeak(env: dict[str, str], seconds: float | str) -> None:
    """Put an ``espeak-ng`` on the daemon's PATH that plays for ``seconds``.

    The daemon plays local speech by running this binary under the playback
    mutex, so a slow one holds the output the way a long sentence does. The
    time is read at each run, so a test changes it between requests. With
    ``_HOLD`` it runs until the test creates ``espeak-release`` (or a generous
    limit passes), so the order of events rests on what the test observed.
    """
    bin_dir = Path(env["PATH"])
    script = bin_dir / "espeak-ng"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "import time\n"
        "from pathlib import Path\n"
        "if '--voices' in sys.argv:\n"
        "    print('Pty Language       Age/Gender VoiceName          File')\n"
        "    print(' 5  en             --/M      English            gmw/en')\n"
        "    raise SystemExit(0)\n"
        "here = Path(__file__).parent\n"
        "with (here / 'espeak-ran').open('a') as ran:\n"
        "    ran.write(' '.join(sys.argv) + '\\n')\n"
        "mode = (here / 'espeak-seconds').read_text()\n"
        "if mode == 'hold':\n"
        f"    limit = time.monotonic() + {_HOLD_LIMIT_S}\n"
        "    release = here / 'espeak-release'\n"
        "    while not release.exists() and time.monotonic() < limit:\n"
        "        time.sleep(0.02)\n"
        "else:\n"
        "    time.sleep(float(mode))\n"
    )
    script.chmod(0o755)
    (bin_dir / "espeak-seconds").write_text(str(seconds))


def _count_in_log(env: dict[str, str], text: str, *, at_least: int) -> None:
    """Wait until the daemon's log carries ``text`` at least ``at_least`` times."""
    deadline = time.monotonic() + _PLAYBACK_WAIT_S
    while _daemon_log(env).count(text) < at_least:
        assert time.monotonic() < deadline, f"{text!r} x{at_least} never logged"
        time.sleep(0.05)


def _fake_players(env: dict[str, str]) -> None:
    """Put an ``ffplay`` and an ``afplay`` on the daemon's PATH that log their argv.

    Whichever the platform runs, each launch appends one line to
    ``players-ran``, so a played file is proved by the player's own record.
    """
    bin_dir = Path(env["PATH"])
    for name in ("ffplay", "afplay"):
        script = bin_dir / name
        script.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "from pathlib import Path\n"
            "with (Path(__file__).parent / 'players-ran').open('a') as ran:\n"
            "    ran.write(' '.join(sys.argv) + '\\n')\n"
        )
        script.chmod(0o755)


def _wait_for_line(path: Path, needle: str) -> str:
    """Return ``path``'s text once it holds ``needle``; fail after a bounded wait."""
    deadline = time.monotonic() + _PLAYBACK_WAIT_S
    while True:
        text = path.read_text() if path.exists() else ""
        if needle in text:
            return text
        assert time.monotonic() < deadline, f"{needle!r} never appeared in {path}"
        time.sleep(0.05)


def test_speech_admitted_before_a_call_does_not_play_when_the_call_frees_the_output(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    """A sentence waiting on the output when a call starts is dropped, not played.

    One sentence holds the output; a second is admitted behind it. The call
    starts while they wait. The second reaches the output after the call
    began, so it must not play, neither over the call nor after hang-up.
    """
    _fake_espeak(voxd_env, _HOLD)
    answers: dict[str, SynthesizeResult | VoxError] = {}

    def speak(name: str) -> None:
        try:
            answers[name] = VoxClientSync().synthesize(
                name, _SPEECH_SPEC, timeout=_PLAYBACK_WAIT_S
            )
        except VoxError as exc:
            answers[name] = exc

    threads = [threading.Thread(target=speak, args=(name,)) for name in ("a", "b")]

    def release_once_the_call_attached() -> None:
        # The call's own audio waits for the output, so its attachment is read
        # from the daemon's call state, not from a sound. A slow runner only
        # delays the release; it cannot reorder the events.
        deadline = time.monotonic() + _PLAYBACK_WAIT_S
        while time.monotonic() < deadline:
            status = _vox(
                voxd_env, "call", "status", "--json", timeout=_PLAYBACK_WAIT_S
            )
            if (
                status.returncode == 0
                and json.loads(status.stdout).get("state") != "idle"
            ):
                break
            time.sleep(0.1)
        (Path(voxd_env["PATH"]) / "espeak-release").touch()

    releaser = threading.Thread(target=release_once_the_call_attached)

    def before() -> None:
        threads[0].start()
        _count_in_log(voxd_env, _DIRECT_PLAY, at_least=1)
        threads[1].start()
        _count_in_log(voxd_env, _ADMITTED, at_least=2)
        releaser.start()

    log = _log_path(voxd_env)
    steps = (
        SendUserTranscript("please add a greeting"),
        SendAgentResponse("Starting a worker on that now.", 1),
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        WaitForLogLine(log, _DROPPED_DIRECT_PLAY),
        HangUp(),
    )
    asyncio.run(_run_call(voxd_env, _script(tmp_path), steps, before=before))
    for thread in (*threads, releaser):
        thread.join(timeout=_PLAYBACK_WAIT_S)

    daemon_log = _daemon_log(voxd_env)
    assert daemon_log.count(_DIRECT_PLAY) == 1
    assert _DROPPED_DIRECT_PLAY in daemon_log
    first, second = answers["a"], answers["b"]
    assert isinstance(first, SynthesizeResult)
    assert first.dropped is None
    assert isinstance(second, SynthesizeResult)
    assert second.dropped == "voice_call"


def test_a_chime_and_speech_requested_after_the_call_ended_are_played(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    """Once the call has ended the line is idle: a chime and speech play again.

    The evidence is the players' own records: the chime player was launched on
    the chime asset, and the speech engine ran.
    """
    _fake_espeak(voxd_env, 0.0)
    _fake_players(voxd_env)
    answers: list[PlayResult | SynthesizeResult] = []

    def ask_after_the_call() -> None:
        vox = VoxClientSync()
        answers.append(vox.chime("done"))
        answers.append(
            vox.synthesize("build finished", _SPEECH_SPEC, timeout=_REPLY_WAIT_S)
        )

    asyncio.run(
        _run_call(
            voxd_env, _script(tmp_path), _AGENT_ENDS_STEPS, after=ask_after_the_call
        )
    )

    bin_dir = Path(voxd_env["PATH"])
    assert [answer.dropped for answer in answers] == [None, None]
    _wait_for_line(bin_dir / "players-ran", "chime_done")
    _wait_for_line(bin_dir / "espeak-ran", "build finished")
    assert "Dropped" not in _daemon_log(voxd_env)

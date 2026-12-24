"""A real voxd answers select_voice over its WebSocket and keeps the choice.

The daemon runs with an empty home and a PATH holding one fake ``espeak-ng``,
so the only usable provider is espeak: no credentials, no network, no audio.
"""

from __future__ import annotations

import json
import socket
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from e2e_call.bare_path import BarePath

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import SelectionResult, VoiceTriple

if TYPE_CHECKING:
    from collections.abc import Generator

pytestmark = pytest.mark.subprocess

_STARTUP_TIMEOUT_S = 30.0
_ESPEAK_VOICES = (
    "Pty Language Age/Gender VoiceName          File        Other Languages\n"
    " 5  en            --/M      English                gmw/en      (en 2)\n"
)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return cast("int", probe.getsockname()[1])


def _fake_espeak(directory: Path) -> None:
    """Install an ``espeak-ng`` that lists one voice, so the provider is usable."""
    script = directory / "espeak-ng"
    script.write_text(
        f"#!{sys.executable}\nimport sys\nsys.stdout.write({_ESPEAK_VOICES!r})\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


def espeak_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    path = BarePath(tmp_path)
    _fake_espeak(Path(path.value))
    return {
        "HOME": str(home),
        "PATH": path.value,
        "PUNT_TELEMETRY": "off",
        "VOX_PCM_OUTPUT": "silent",
    }


def _wait_for_files(run_dir: Path, daemon: subprocess.Popen[bytes]) -> tuple[int, str]:
    deadline = time.monotonic() + _STARTUP_TIMEOUT_S
    port_file, token_file = run_dir / "serve.port", run_dir / "serve.token"
    while time.monotonic() < deadline:
        if daemon.poll() is not None:
            msg = f"voxd exited early with {daemon.returncode}"
            raise RuntimeError(msg)
        if port_file.is_file() and token_file.is_file():
            return int(port_file.read_text().strip()), token_file.read_text().strip()
        time.sleep(0.1)
    msg = "voxd did not publish its port"
    raise TimeoutError(msg)


@contextmanager
def running_voxd(env: dict[str, str]) -> Generator[VoxClientSync]:
    """Run a real voxd under *env* and yield a client bound to it."""
    run_dir = Path(env["HOME"]) / ".punt-labs" / "vox" / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "serve.port").unlink(missing_ok=True)
    process = subprocess.Popen(
        [sys.executable, "-m", "punt_vox.daemon.daemon", "--port", str(_free_port())],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        port, token = _wait_for_files(run_dir, process)
        yield VoxClientSync(port=port, token=token)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def test_select_voice_rpc_roundtrip(tmp_path: Path) -> None:
    """One RPC: a partial request in, the whole triple and a result code out."""
    with running_voxd(espeak_env(tmp_path)) as vox:
        first = vox.select_voice(SelectionRequest())
        assert first.triple == VoiceTriple("espeak", "", "en")
        assert first.result is SelectionResult.ok

        changed = vox.select_voice(SelectionRequest(voice="english"))
        assert changed.triple == VoiceTriple("espeak", "", "english")
        assert changed.result is SelectionResult.ok

        no_key = vox.select_voice(SelectionRequest(provider="elevenlabs"))
        assert no_key.result is SelectionResult.no_credentials
        assert no_key.triple == VoiceTriple("espeak", "", "english")
        assert "elevenlabs" in no_key.message.lower()

        unknown = vox.select_voice(SelectionRequest(voice="nobody"))
        assert unknown.result is SelectionResult.unknown_voice
        assert unknown.triple == VoiceTriple("espeak", "", "english")


def test_select_voice_choice_survives_a_daemon_restart(tmp_path: Path) -> None:
    """The daemon persists the choice itself: a new daemon returns the same triple."""
    env = espeak_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(voice="english"))
    with running_voxd(env) as vox:
        assert vox.select_voice(SelectionRequest()).triple == VoiceTriple(
            "espeak", "", "english"
        )


def test_select_voice_choices_are_per_repo_and_survive_a_daemon_restart(
    tmp_path: Path,
) -> None:
    """A repo's choice is its own; a repo with none reads the machine default."""
    env = espeak_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="english"))
        assert vox.select_voice(SelectionRequest(repo="/work/b")).triple == VoiceTriple(
            "espeak", "", "en"
        )
    with running_voxd(env) as vox:
        assert vox.select_voice(SelectionRequest(repo="/work/a")).triple == VoiceTriple(
            "espeak", "", "english"
        )
        assert vox.select_voice(SelectionRequest()).triple == VoiceTriple(
            "espeak", "", "en"
        )


def test_stored_choices_whose_providers_lost_credentials_do_not_fault_a_restart(
    tmp_path: Path,
) -> None:
    """A store naming providers with no key loads; speech stays pinned.

    The file holds a default and one repo's choice, both for providers this
    daemon has no credentials for, as after a key was removed between runs.
    """
    env = espeak_env(tmp_path)
    store = Path(env["HOME"]) / ".punt-labs" / "vox" / "voice-selection.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    elevenlabs = {"provider": "elevenlabs", "model": "eleven_v3", "voice": "matilda"}
    polly = {"provider": "polly", "model": "", "voice": "Joanna"}
    store.write_text(
        json.dumps({"default": elevenlabs, "repos": [{"repo": "/work/a", **polly}]})
    )
    with running_voxd(env) as vox:
        reply = vox.select_voice(SelectionRequest(repo="/work/a"))
        assert reply.result is SelectionResult.no_credentials
        assert reply.triple == VoiceTriple("polly", "", "Joanna")
        assert not reply.reselected
        assert "Restore" in reply.message
        assert vox.select_voice(SelectionRequest()).triple == VoiceTriple(
            "elevenlabs", "eleven_v3", "matilda"
        )

"""The real ``vox`` binary sets provider, model and voice on a real voxd.

The daemon is the one ``test_voice_selection_subprocess`` runs: an empty home and
one fake ``espeak-ng``, so espeak is the only usable provider. The CLI runs in a
throwaway git repo and finds the daemon through the same home.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from test_voice_selection_subprocess import espeak_env, running_voxd

if TYPE_CHECKING:
    from collections.abc import Mapping

pytestmark = pytest.mark.subprocess

_VOX = Path(sys.executable).parent / "vox"


def _vox(
    args: list[str], env: Mapping[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    """Run the installed ``vox`` in *cwd* and return its exit code and output."""
    return subprocess.run(
        [str(_VOX), *args],
        env=dict(env),
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _repo(parent: Path, name: str) -> Path:
    repo = parent / name
    (repo / ".git").mkdir(parents=True)
    return repo


def test_status_distinguishes_saved_voice_from_readiness(tmp_path: Path) -> None:
    env = espeak_env(tmp_path)
    repo = _repo(tmp_path, "repo")
    store = Path(env["HOME"]) / ".punt-labs/vox/voice-selection.json"
    store.parent.mkdir(parents=True)
    choice = {"provider": "elevenlabs", "model": "eleven_v3", "voice": "matilda"}
    store.write_text(json.dumps({"default": choice, "repos": []}))
    with running_voxd(env):
        status = _vox(["status", "--json"], env, repo)
        assert status.returncode == 0, status.stderr
        fields = json.loads(status.stdout)
        assert choice.items() <= fields.items()
        assert "Restore" in fields["selection_error"]
        assert "Restore" in _vox(["status"], env, repo).stdout
        assert _vox(["provider", "espeak"], env, repo).returncode == 0
        recovered = json.loads(_vox(["status", "--json"], env, repo).stdout)
        assert recovered["provider"] == "espeak"
        assert "selection_error" not in recovered


def test_provider_then_model_then_voice_then_read_back(tmp_path: Path) -> None:
    """Each command sends one partial request; the triple reads back from voxd."""
    env = espeak_env(tmp_path)
    repo = _repo(tmp_path, "repo")
    with running_voxd(env):
        provider = _vox(["provider", "espeak", "--json"], env, repo)
        assert provider.returncode == 0, provider.stderr
        assert json.loads(provider.stdout) == {
            "provider": "espeak",
            "model": "",
            "voice": "en",
            "result": "ok",
            "reselected": False,
            "message": "",
        }

        no_model = _vox(["model", "nonesuch"], env, repo)
        assert no_model.returncode == 1
        assert no_model.stderr.splitlines()[0].startswith("Error: ")
        assert "result: unknownModel" in no_model.stderr
        assert "provider: espeak" in no_model.stderr

        voice = _vox(["voice", "english"], env, repo)
        assert voice.returncode == 0, voice.stderr
        assert voice.stdout.splitlines() == [
            "provider: espeak",
            "model: ",
            "Speaker: english",
            "result: ok",
        ]

        listed = json.loads(_vox(["voice", "--json"], env, repo).stdout)
        assert listed["provider"] == "espeak"
        assert listed["current"] == "english"

        current = json.loads(_vox(["provider", "--json"], env, repo).stdout)
        assert current["current"] == "espeak"


def test_a_refusal_exits_1_and_leaves_the_choice(tmp_path: Path) -> None:
    """A provider with no credentials is refused with ``noCredentials``."""
    env = espeak_env(tmp_path)
    repo = _repo(tmp_path, "repo")
    with running_voxd(env):
        _vox(["voice", "english"], env, repo)

        refused = _vox(["provider", "elevenlabs"], env, repo)

        assert refused.returncode == 1
        assert "result: noCredentials" in refused.stderr
        assert "Speaker: english" in refused.stderr


def test_one_repos_choice_is_not_anothers(tmp_path: Path) -> None:
    """A voice set in one repo leaves a second repo on the machine default."""
    env = espeak_env(tmp_path)
    first, second = _repo(tmp_path, "first"), _repo(tmp_path, "second")
    with running_voxd(env):
        assert _vox(["voice", "english"], env, first).returncode == 0

        voice = json.loads(_vox(["voice", "--json"], env, second).stdout)

        assert voice["current"] == "en"

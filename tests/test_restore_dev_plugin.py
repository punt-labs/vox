"""scripts/restore-dev-plugin.sh restores plugin.json and the dev commands."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _host_tools import BASH, GIT

pytestmark = pytest.mark.subprocess

_SCRIPT = Path(__file__).parent.parent / "scripts" / "restore-dev-plugin.sh"
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        [*_GIT, "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


def _repo(tmp_path: Path, *, with_commands: bool) -> Path:
    """Return a repo whose parent commit is dev state and whose head is release."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(_SCRIPT, repo / "scripts" / "restore-dev-plugin.sh")
    manifest = repo / "plugin" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name": "vox-dev"}\n')
    if with_commands:
        (repo / "plugin" / "commands").mkdir()
        (repo / "plugin" / "commands" / "call-dev.md").write_text("dev\n")
    subprocess.run([GIT, "init", "-q", str(repo)], check=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "dev state")
    manifest.write_text('{"name": "vox"}\n')
    if with_commands:
        (repo / "plugin" / "commands" / "call-dev.md").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "prepare plugin for release")
    return repo


def _run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH, str(repo / "scripts" / "restore-dev-plugin.sh")],
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_parent_with_a_commands_directory_gets_its_dev_commands_back(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, with_commands=True)
    done = _run(repo)
    assert done.returncode == 0, done.stderr
    assert (repo / "plugin" / "commands" / "call-dev.md").read_text() == "dev\n"
    assert "plugin/commands/call-dev.md" in _git(
        repo, "diff", "--cached", "--name-only"
    )


def test_a_parent_without_a_commands_directory_restores_only_the_manifest(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, with_commands=False)
    done = _run(repo)
    assert done.returncode == 0, done.stderr
    assert not (repo / "plugin" / "commands").exists()
    assert _git(repo, "diff", "--cached", "--name-only").split() == [
        "plugin/.claude-plugin/plugin.json"
    ]


def test_the_manifest_is_the_dev_one_in_both_cases(tmp_path: Path) -> None:
    for name, with_commands in (("a", True), ("b", False)):
        repo = _repo(tmp_path / name, with_commands=with_commands)
        _run(repo)
        manifest = repo / "plugin" / ".claude-plugin" / "plugin.json"
        assert "vox-dev" in manifest.read_text()

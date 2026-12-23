"""The release scripts remove every -dev copy for the tag and restore it after.

``release-plugin.sh`` deletes the ``*-dev`` commands and skills before the
release commit, so the marketplace never installs them;
``restore-dev-plugin.sh`` brings them back from that commit's parent.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _host_tools import BASH, GIT

pytestmark = pytest.mark.subprocess

_SCRIPTS = Path(__file__).parent.parent / "scripts"
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
_DEV_FILES = (
    "plugin/commands/call-dev.md",
    "plugin/skills/music-create-dev/SKILL.md",
)


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        [*_GIT, "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


def _dev_repo(tmp_path: Path) -> Path:
    """Return a repo in dev state with one dev command and one dev skill."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for script in ("release-plugin.sh", "restore-dev-plugin.sh"):
        shutil.copy(_SCRIPTS / script, repo / "scripts" / script)
    files = {
        "plugin/.claude-plugin/plugin.json": '{"name": "vox-dev"}\n',
        "plugin/commands/call.md": "prod\n",
        "plugin/skills/music-create/SKILL.md": "prod\n",
        **dict.fromkeys(_DEV_FILES, "dev\n"),
    }
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    subprocess.run([GIT, "init", "-q", str(repo)], check=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "dev state")
    return repo


def _run(repo: Path, script: str) -> None:
    done = subprocess.run(
        [BASH, str(repo / "scripts" / script)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", **_git_env()},
    )
    assert done.returncode == 0, done.stdout + done.stderr


def _git_env() -> dict[str, str]:
    return {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "HOME": "/nonexistent",
    }


def test_the_release_commit_carries_no_dev_copy(tmp_path: Path) -> None:
    repo = _dev_repo(tmp_path)
    _run(repo, "release-plugin.sh")
    tracked = _git(repo, "ls-files").split()
    assert [path for path in _DEV_FILES if path in tracked] == []
    assert "plugin/commands/call.md" in tracked
    assert "plugin/skills/music-create/SKILL.md" in tracked


def test_the_restore_brings_every_dev_copy_back(tmp_path: Path) -> None:
    repo = _dev_repo(tmp_path)
    _run(repo, "release-plugin.sh")
    _run(repo, "restore-dev-plugin.sh")
    staged = _git(repo, "diff", "--cached", "--name-only").split()
    for path in _DEV_FILES:
        assert (repo / path).read_text() == "dev\n"
        assert path in staged


def test_the_restore_does_not_stage_an_untracked_draft(tmp_path: Path) -> None:
    repo = _dev_repo(tmp_path)
    _run(repo, "release-plugin.sh")
    draft = repo / "plugin" / "skills" / "draft" / "SKILL.md"
    draft.parent.mkdir()
    draft.write_text("work in progress\n")
    _run(repo, "restore-dev-plugin.sh")
    staged = _git(repo, "diff", "--cached", "--name-only").split()
    assert "plugin/skills/draft/SKILL.md" not in staged

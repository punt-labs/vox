"""Drive one coding worker's whole life through the CLI, a real voxd and real tmux.

``claude`` is a stand-in that only reads its terminal, so no coding session
runs and nothing is paid for. tmux runs in a directory of its own, so the
workers of a voxd already on this machine are never seen or touched.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from _host_tools import GIT

from .test_call_e2e import _daemon, _vox

if TYPE_CHECKING:
    from collections.abc import Generator

_TMUX = shutil.which("tmux")
_TIMEOUT_S = 60.0

pytestmark = [
    pytest.mark.call_e2e,
    pytest.mark.skipif(_TMUX is None, reason="tmux is required"),
]


@final
class WorkerCommands:
    """Run ``vox worker`` verbs against the daemon under test."""

    __slots__ = ("_env", "_repo")
    _env: dict[str, str]
    _repo: Path

    def __new__(cls, env: dict[str, str], repo: Path) -> Self:
        """Bind the daemon's environment and the repository it allows."""
        self = super().__new__(cls)
        self._env = env
        self._repo = repo
        return self

    @property
    def repo(self) -> Path:
        """The repository workers may start in."""
        return self._repo

    def run(self, *args: str) -> str:
        """Run one verb that must succeed and return what it printed."""
        done = _vox(self._env, "worker", *args, timeout=_TIMEOUT_S)
        assert done.returncode == 0, f"{args}: {done.stdout}{done.stderr}"
        return done.stdout

    def refused(self, *args: str) -> str:
        """Run one verb that must be refused and return the reason."""
        done = _vox(self._env, "worker", *args, timeout=_TIMEOUT_S)
        assert done.returncode == 1, f"{args}: {done.stdout}{done.stderr}"
        return done.stderr

    def start(self) -> dict[str, object]:
        """Start one worker and return its record."""
        reply = self.run("start", "--task", "wait", "--project", str(self._repo))
        return cast("dict[str, object]", json.loads(reply))

    def states(self) -> dict[str, str]:
        """Return each listed worker's state by its id."""
        rows = cast("list[dict[str, str]]", json.loads(self.run("list")))
        return {row["id"]: row["state"] for row in rows}


def _executable(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def _add_worker_programs(directory: Path, sockets: Path) -> None:
    """Put on the bare PATH what a worker launch runs, and nothing it could pay for."""
    _executable(directory / "claude", "while read -r line; do :; done")
    _executable(
        directory / "tmux", f'TMUX_TMPDIR="{sockets}" exec "{_TMUX}" "$@"'
    )  # voxd drops TMUX_TMPDIR from what it passes on, so the wrapper sets it.
    for name in ("env", "systemd-run"):
        if (found := shutil.which(name)) is not None:
            (directory / name).symlink_to(found)


@pytest.fixture
def workers(voxd_env: dict[str, str], tmp_path: Path) -> Generator[WorkerCommands]:
    """Run a voxd that can launch workers in one committed repository."""
    repo = tmp_path / "repo"
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(
        [GIT, "-C", str(repo), *identity, "commit", "-q", "--allow-empty", "-m", "one"],
        check=True,
    )
    # A socket path has about 100 characters, so its directory must be short.
    with tempfile.TemporaryDirectory(prefix="vox-e2e-", dir="/tmp") as sockets:
        directory = Path(voxd_env["PATH"])
        _add_worker_programs(directory, Path(sockets))
        try:
            with _daemon(voxd_env):
                yield WorkerCommands(voxd_env, repo)
        finally:
            subprocess.run(
                [str(directory / "tmux"), "-L", "vox-workers", "kill-server"],
                check=False,
                capture_output=True,
            )


def test_a_worker_starts_stops_and_retires(workers: WorkerCommands) -> None:
    record = workers.start()
    worker_id, worktree = str(record["id"]), Path(str(record["worktree"]))
    assert worktree.is_dir()
    assert workers.states() == {worker_id: "starting"}
    assert "running" in workers.refused("retire", worker_id)

    assert json.loads(workers.run("stop", worker_id))["state"] == "stopped"
    assert worktree.is_dir()
    assert workers.states() == {worker_id: "stopped"}

    assert json.loads(workers.run("retire", worker_id))["id"] == worker_id
    assert not worktree.exists()
    assert workers.states() == {}


def test_unsaved_work_is_kept_until_the_retire_is_forced(
    workers: WorkerCommands,
) -> None:
    record = workers.start()
    worker_id, worktree = str(record["id"]), Path(str(record["worktree"]))
    workers.run("stop", worker_id)
    (worktree / "notes.txt").write_text("not committed\n")

    assert "uncommitted" in workers.refused("retire", worker_id)
    assert (worktree / "notes.txt").is_file()

    workers.run("retire", worker_id, "--force")
    assert not worktree.exists()
    assert workers.states() == {}


def test_a_disallowed_repository_starts_no_worker(workers: WorkerCommands) -> None:
    repo = str(workers.repo.resolve())
    assert workers.run("repos").split() == [repo]
    workers.run("disallow", repo)
    assert workers.run("repos") == ""
    workers.refused("start", "--task", "wait", "--project", repo)
    assert workers.states() == {}

    workers.run("allow", repo)
    assert workers.run("repos").split() == [repo]


@pytest.mark.parametrize("lost", [False, True])
def test_a_worker_of_a_linked_worktree_retires(
    workers: WorkerCommands, tmp_path: Path, lost: bool
) -> None:
    linked = tmp_path / "linked"
    subprocess.run(
        [GIT, "-C", str(workers.repo), "worktree", "add", "-q", str(linked)],
        check=True,
    )
    workers.run("allow", str(linked))
    started = workers.run("start", "--task", "wait", "--project", str(linked))
    record = cast("dict[str, object]", json.loads(started))
    worker_id, worktree = str(record["id"]), Path(str(record["worktree"]))
    workers.run("stop", worker_id)

    if lost:
        shutil.rmtree(linked)
        workers.run("retire", worker_id, "--force")
    else:
        workers.run("retire", worker_id)
    assert not worktree.exists()
    assert workers.states() == {}
    for listing in (("branch", "--list"), ("worktree", "list")):
        left = subprocess.run(
            [GIT, "-C", str(workers.repo), *listing],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert worker_id not in left

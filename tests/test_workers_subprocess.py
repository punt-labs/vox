"""Real git worktrees and the dedicated tmux worker transport."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from _host_tools import GIT, TMUX
from test_workers import TrivialProfile
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.cli.commands.worker_requests import WorkerRequests
from punt_vox.core.config import ConfigStore
from punt_vox.daemon.repo_spellings import RepoSpellings
from punt_vox.daemon.workers.command import run_worker_tmux
from punt_vox.daemon.workers.contracts import WorkerLaunch
from punt_vox.daemon.workers.policy import WorkerRepoPolicy
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

pytestmark = pytest.mark.subprocess


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")
@pytest.mark.parametrize("words", ["x;", "x\\;", ";", "a ; b"])
def test_real_tmux_steering_preserves_semicolons(tmp_path: Path, words: str) -> None:
    handle = f"vox-verbatim-{uuid4()}"
    run_worker_tmux(
        "new-session",
        "-d",
        "-s",
        handle,
        "-c",
        str(tmp_path),
        sys.executable,
        "-c",
        (
            "import sys, time; from pathlib import Path; "
            "Path('ready').write_text('ready'); "
            "Path('received').write_text(sys.stdin.readline()); time.sleep(60)"
        ),
        check=True,
    )
    try:
        _until_file(tmp_path / "ready", "ready")
        TmuxWorkerProvider().steer(
            handle, words, urgent=False, profile=TrivialProfile()
        )
        assert _until_file(tmp_path / "received", "\n") == words + "\n"
    finally:
        run_worker_tmux("kill-session", "-t", f"={handle}", check=True)


def test_policy_requires_allowlisted_top_level_and_creates_worktree(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([GIT, "init", str(repo)], check=True, capture_output=True)
    subprocess.run(
        [
            GIT,
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "initial",
        ],
        check=True,
        capture_output=True,
    )
    config = ConfigStore(tmp_path / "config")
    config.write_fields({"worker_repos": repr([str(repo)])})
    policy = WorkerRepoPolicy(config)
    assert policy.resolve(str(repo)) == repo.resolve()
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    assert policy.resolve(str(alias)) == repo.resolve()
    child = repo / "child"
    child.mkdir()
    config.write_fields({"worker_repos": repr([str(child)])})
    with pytest.raises(ValueError, match="top level"):
        policy.resolve(str(child))
    config.write_fields({"worker_repos": "not a list"})
    with pytest.raises(ValueError, match="list of repository paths"):
        policy.resolve(str(repo))
    worktree = tmp_path / "worker" / "worktree"
    policy.create(repo, worktree, "vox-worker/test")
    assert (worktree / ".git").is_file()
    branch = subprocess.run(
        [GIT, "-C", str(worktree), "branch", "--show-current"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert branch.stdout.strip() == "vox-worker/test"


def _until_file(path: Path, contains: str) -> str:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and contains in (content := path.read_text()):
            return content
        time.sleep(0.02)
    raise AssertionError(f"{path} did not contain {contains!r}")


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")
def test_real_tmux_literal_steering_clean_env_and_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = TmuxWorkerProvider()
    profile = TrivialProfile()
    worker_id = str(uuid4())
    handle = f"vox-test-{worker_id}"
    monkeypatch.setenv("VOX_WORKER_SECRET_TEST", "must-not-leak")
    provider.start(WorkerLaunch(handle, worker_id, tmp_path, "task"), profile)
    try:
        assert provider.status(handle)
        environment = _until_file(tmp_path / "environment", "HOME=")
        assert "VOX_WORKER_SECRET_TEST" not in environment
        assert "must-not-leak" not in environment
        before = time.monotonic()
        provider.steer(
            handle, "literal $(touch injected); end", urgent=False, profile=profile
        )
        assert time.monotonic() - before >= profile.settle_delay
        assert "literal $(touch injected); end" in _until_file(
            tmp_path / "received", "end"
        )
        assert not (tmp_path / "injected").exists()
        pane = subprocess.run(
            [
                TMUX,
                "-L",
                "vox-workers",
                "display-message",
                "-p",
                "-t",
                f"={handle}:",
                "#{pane_pid}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        pid = int(pane.stdout.strip())
    finally:
        provider.stop(handle)
    assert not provider.status(handle)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        pytest.fail("worker pane process survived stop")
    provider.stop(handle)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")
def test_a_worker_starts_while_the_last_session_is_ending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tmux refuses a new session while its server is shutting down.

    The server exits with its last session, so a start that meets that exit
    is refused once and succeeds when tried again.
    """
    programs = tmp_path / "bin"
    programs.mkdir()
    refused = tmp_path / "refused"
    wrapper = programs / "tmux"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'if [ ! -e "{refused}" ]; then\n'
        f'  : > "{refused}"\n'
        '  echo "server exited unexpectedly" >&2\n'
        "  exit 1\n"
        "fi\n"
        f'exec "{os.fspath(TMUX)}" "$@"\n'
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    provider = TmuxWorkerProvider()
    worker_id = str(uuid4())
    handle = f"vox-test-{worker_id}"
    provider.start(WorkerLaunch(handle, worker_id, tmp_path, "task"), TrivialProfile())
    try:
        assert refused.exists()
        assert provider.status(handle)
    finally:
        provider.stop(handle)


def test_allow_accepts_a_real_top_level_and_refuses_its_child(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([GIT, "init", "-q", str(repo)], check=True)
    (repo / "child").mkdir()
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    assert policy.allow(str(repo)) == (str(repo.resolve()),)
    with pytest.raises(ValueError, match="not a git repository top level"):
        policy.allow(str(repo / "child"))
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError, match="not a git repository top level"):
        policy.allow(str(plain))
    assert policy.resolve(str(repo)) == repo.resolve()
    assert policy.disallow(RepoSpellings(str(repo))) == ()


def test_allow_then_disallow_a_relative_spelling_of_a_real_top_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``vox worker allow .`` then ``vox worker disallow .`` removes the entry.

    allow stores the resolved top level; disallow resolves the same spelling
    before matching, so the two name one entry. A stored entry that does not
    resolve is still removable by typing it exactly.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([GIT, "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    sent: list[tuple[str, dict[str, str]]] = []
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))

    async def request(_self: object, operation: str, **fields: str) -> object:
        sent.append((operation, fields))
        if operation == "allow":
            return list(policy.allow(fields["project"]))
        return list(policy.disallow(RepoSpellings(fields["project"])))

    monkeypatch.setattr(WorkerRequests, "request", request)
    allowed = CliRunner().invoke(app, ["worker", "allow", "."])
    assert allowed.exit_code == 0, allowed.output
    assert allowed.output == f"{repo.resolve()}\n"
    disallowed = CliRunner().invoke(app, ["worker", "disallow", "."])
    assert disallowed.exit_code == 0, disallowed.output
    assert disallowed.output == ""
    assert policy.repos() == ()
    assert [fields["project"] for _, fields in sent] == [str(repo.resolve())] * 2

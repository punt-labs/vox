"""Worker boundary failures must be explicit, bounded and non-destructive."""

from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from test_workers import TrivialProfile

from punt_vox.core.config import ConfigStore
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.daemon.repo_spellings import RepoSpellings
from punt_vox.daemon.workers.command import WorkerCommand
from punt_vox.daemon.workers.policy import WorkerRepoPolicy
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider
from punt_vox.daemon.workers.tmux_probe import TmuxProbe
from punt_vox.daemon.workers.trust import ClaudeTrust


@pytest.mark.parametrize("raw", ["42", "['/repo', None]"])
def test_invalid_allowlists_fail_before_git(tmp_path: Path, raw: str) -> None:
    config = Mock(spec=ConfigStore)
    config.read_field.return_value = raw
    with (
        patch("punt_vox.daemon.workers.policy.subprocess.run") as git,
        pytest.raises(ValueError, match="list of repository paths"),
    ):
        WorkerRepoPolicy(config).resolve(str(tmp_path))
    git.assert_not_called()


@pytest.mark.parametrize("broken", ["root", "projects", "project"])
def test_malformed_trust_maps_are_retained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    worktree = tmp_path / "worktree"
    data = (
        []
        if broken == "root"
        else {"projects": [] if broken == "projects" else {str(worktree): []}}
    )
    path = tmp_path / ".claude.json"
    contents = json.dumps(data)
    path.write_text(contents)
    with pytest.raises(ValueError, match="must be"):
        ClaudeTrust().update(worktree, accepted=True)
    assert path.read_text() == contents
    assert not (tmp_path / ".claude.json.lock").exists()


def test_trust_cleanup_retains_other_project_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    worktree = tmp_path / "worktree"
    path = tmp_path / ".claude.json"
    path.write_text(
        json.dumps(
            {
                "projects": {
                    str(worktree): {"theme": "dark", "hasTrustDialogAccepted": True}
                }
            }
        )
    )
    ClaudeTrust().update(worktree, accepted=False)
    assert json.loads(path.read_text()) == {
        "projects": {str(worktree): {"theme": "dark"}}
    }


def test_strict_record_reader_refuses_corruption_without_removing_it(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    path = tmp_path / "workers" / "broken.json"
    path.write_text("{")
    with pytest.raises(ValueError):
        records.load()
    assert path.read_text() == "{"


def test_unknown_cgroup_fails_launch_closed() -> None:
    with (
        patch("punt_vox.daemon.workers.command.sys.platform", "linux"),
        patch.object(Path, "read_text", side_effect=OSError("proc unavailable")),
        pytest.raises(RuntimeError, match="Cannot identify"),
    ):
        WorkerCommand("new-session").run(check=True)


def test_stop_tolerates_a_pane_process_disappearing() -> None:
    with (
        patch.object(
            TmuxWorkerProvider,
            "_run",
            side_effect=[
                subprocess.CompletedProcess([], 0),
                subprocess.CompletedProcess([], 0, stdout="123"),
                subprocess.CompletedProcess([], 0),
            ],
        ) as run,
        patch(
            "punt_vox.daemon.workers.tmux.os.getpgid", side_effect=ProcessLookupError
        ),
        patch.object(TmuxProbe, "wait_for_exit") as finish,
    ):
        TmuxWorkerProvider().stop("worker")
    assert run.call_args.args == ("kill-session", "-t", "=worker")
    finish.assert_not_called()


def test_stop_does_not_report_an_unverified_pane_as_stopped() -> None:
    with (
        patch.object(
            TmuxWorkerProvider,
            "_run",
            side_effect=[
                subprocess.CompletedProcess([], 0),
                subprocess.CompletedProcess([], 0, stdout="123"),
                subprocess.CompletedProcess([], 0),
            ],
        ) as run,
        patch("punt_vox.daemon.workers.tmux.os.getpgid", return_value=42),
        patch.object(
            TmuxProbe, "wait_for_exit", side_effect=RuntimeError("unverified group")
        ) as finish,
        pytest.raises(RuntimeError, match="unverified group"),
    ):
        TmuxWorkerProvider().stop("worker")
    assert run.call_args.args == ("kill-session", "-t", "=worker")
    finish.assert_called_once_with(42)


def test_transport_forwards_the_selected_profiles_progress() -> None:
    with patch.object(
        TrivialProfile, "progress", return_value={"detail": "ready"}
    ) as progress:
        assert TmuxWorkerProvider().progress("identity", TrivialProfile()) == {
            "detail": "ready"
        }
    progress.assert_called_once_with("identity")


def _git_toplevel(toplevel: Path) -> Mock:
    return Mock(stdout=f"{toplevel}\n")


def test_allow_stores_the_resolved_top_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with patch(
        "punt_vox.daemon.workers.policy.subprocess.run",
        return_value=_git_toplevel(repo.resolve()),
    ):
        assert policy.allow("~/alias") == (str(repo.resolve()),)
        assert policy.allow(str(repo)) == (str(repo.resolve()),)
    assert policy.repos() == (str(repo.resolve()),)


def test_allow_refuses_a_subdirectory_and_a_missing_path(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    child = repo / "child"
    child.mkdir(parents=True)
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with (
        patch(
            "punt_vox.daemon.workers.policy.subprocess.run",
            return_value=_git_toplevel(repo.resolve()),
        ),
        pytest.raises(ValueError, match="not a git repository top level"),
    ):
        policy.allow(str(child))
    with pytest.raises(ValueError, match="not a directory"):
        policy.allow(str(tmp_path / "missing"))
    assert policy.repos() == ()


def test_allow_refuses_a_directory_outside_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with (
        patch(
            "punt_vox.daemon.workers.policy.subprocess.run",
            side_effect=subprocess.CalledProcessError(128, ["git"]),
        ),
        pytest.raises(ValueError, match="not a git repository top level"),
    ):
        policy.allow(str(plain))
    assert policy.repos() == ()


def test_disallow_removes_by_resolved_path_even_when_gone(tmp_path: Path) -> None:
    config = ConfigStore(tmp_path / "config")
    gone = tmp_path / "gone"
    kept = tmp_path / "kept"
    config.write_fields({"worker_repos": repr([str(gone), str(kept)])})
    policy = WorkerRepoPolicy(config)
    assert policy.disallow(RepoSpellings(str(tmp_path / "x" / ".." / "gone"))) == (
        str(kept),
    )
    assert policy.repos() == (str(kept),)
    with pytest.raises(ValueError, match="not allowlisted"):
        policy.disallow(RepoSpellings(str(gone)))


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ("   ", "blank"),
        ("", "blank"),
        ("relative/repo", "not absolute"),
        ("/", "the filesystem root"),
        ("/../", "the filesystem root"),
    ],
)
def test_bad_allowlist_entries_are_rejected_by_name(
    tmp_path: Path, entry: str, reason: str
) -> None:
    """A blank, relative or root entry never becomes a repository."""
    config = ConfigStore(tmp_path / "config")
    config.write_fields({"worker_repos": repr([entry])})
    policy = WorkerRepoPolicy(config)
    with pytest.raises(ValueError, match=f"worker_repos entry {reason}: {entry!r}"):
        policy.repos()
    with pytest.raises(ValueError, match=f"worker_repos entry {reason}: {entry!r}"):
        policy.resolve(str(tmp_path))


@pytest.mark.parametrize(
    ("entry", "reason"),
    [("   ", "blank"), ("relative/repo", "not absolute"), ("/", "the filesystem root")],
)
def test_allow_refuses_bad_entries_before_git(
    tmp_path: Path, entry: str, reason: str
) -> None:
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with (
        patch("punt_vox.daemon.workers.policy.subprocess.run") as git,
        pytest.raises(ValueError, match=f"worker_repos entry {reason}: {entry!r}"),
    ):
        policy.allow(entry)
    git.assert_not_called()
    assert policy.repos() == ()


@pytest.mark.parametrize("entry", ["relative/repo", "/"])
def test_disallow_refuses_only_what_is_not_stored(tmp_path: Path, entry: str) -> None:
    """Disallow validates nothing but blankness: an unstored entry is the refusal."""
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with pytest.raises(ValueError, match=f"not allowlisted: {entry}"):
        policy.disallow(RepoSpellings(entry))
    assert policy.repos() == ()


def test_allow_round_trips_a_path_with_an_apostrophe(tmp_path: Path) -> None:
    """repr() would switch to double quotes, which the frontmatter refuses."""
    repo = tmp_path / "Jim's repo"
    repo.mkdir()
    config = ConfigStore(tmp_path / "config")
    policy = WorkerRepoPolicy(config)
    with patch(
        "punt_vox.daemon.workers.policy.subprocess.run",
        return_value=_git_toplevel(repo.resolve()),
    ):
        assert policy.allow(str(repo)) == (str(repo.resolve()),)
    stored = config.read_field("worker_repos")
    assert stored is not None
    assert '"' not in stored
    assert WorkerRepoPolicy(config).repos() == (str(repo.resolve()),)
    assert policy.disallow(RepoSpellings(str(repo))) == ()


def test_allow_refuses_a_path_with_a_double_quote_by_name(tmp_path: Path) -> None:
    repo = tmp_path / 'say "hi"'
    repo.mkdir()
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with (
        patch("punt_vox.daemon.workers.policy.subprocess.run") as git,
        pytest.raises(
            ValueError, match=f"worker_repos entry has a double quote: {str(repo)!r}"
        ),
    ):
        policy.allow(str(repo))
    git.assert_not_called()
    assert policy.repos() == ()


_FENCED = '---\nprovider: "elevenlabs"\nvoice: "fin"\nlog_level: "debug"\n---\n'


def _global_config(tmp_path: Path) -> tuple[ConfigStore, Path]:
    config = ConfigStore(tmp_path / "config")
    (tmp_path / "config").mkdir()
    return config, tmp_path / "config" / "vox.md"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_allowlist_file_raises_instead_of_reading_as_empty(
    tmp_path: Path,
) -> None:
    """H2: a policy file that will not open is a fault, never an empty policy."""
    config, path = _global_config(tmp_path)
    path.write_text(_FENCED + "", encoding="utf-8")
    config.write_fields({"worker_repos": repr([str(tmp_path)])})
    path.chmod(0)
    policy = WorkerRepoPolicy(config)
    try:
        with pytest.raises(ConfigUnreadableError):
            policy.repos()
        with pytest.raises(ConfigUnreadableError):
            policy.disallow(RepoSpellings(str(tmp_path)))
        with (
            patch(
                "punt_vox.daemon.workers.policy.subprocess.run",
                return_value=_git_toplevel(tmp_path.resolve()),
            ),
            pytest.raises(ConfigUnreadableError),
        ):
            policy.allow(str(tmp_path))
    finally:
        path.chmod(0o600)


def test_a_non_utf8_allowlist_file_raises_instead_of_reading_as_empty(
    tmp_path: Path,
) -> None:
    config, path = _global_config(tmp_path)
    path.write_bytes(b"---\nworker_repos: \"['/repo']\"\n\xff\n---\n")
    policy = WorkerRepoPolicy(config)
    with pytest.raises(UnicodeDecodeError):
        policy.repos()
    with pytest.raises(UnicodeDecodeError):
        policy.disallow(RepoSpellings("/repo"))


def test_allow_refuses_a_file_without_a_closing_fence_and_leaves_it_intact(
    tmp_path: Path,
) -> None:
    """H3: never rebuild vox.md from worker_repos alone, losing every other field."""
    config, path = _global_config(tmp_path)
    broken = '---\nprovider: "elevenlabs"\nvoice: "fin"\nlog_level: "debug"\n'
    path.write_bytes(broken.encode())
    repo = tmp_path / "repo"
    repo.mkdir()
    policy = WorkerRepoPolicy(config)
    with (
        patch(
            "punt_vox.daemon.workers.policy.subprocess.run",
            return_value=_git_toplevel(repo.resolve()),
        ),
        pytest.raises(OSError, match="no closing ---") as refused,
    ):
        policy.allow(str(repo))
    assert refused.value.filename == str(path)
    assert path.read_bytes() == broken.encode()


def test_allow_edits_in_place_and_keeps_the_other_fields(tmp_path: Path) -> None:
    config, path = _global_config(tmp_path)
    path.write_text(_FENCED, encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    policy = WorkerRepoPolicy(config)
    with patch(
        "punt_vox.daemon.workers.policy.subprocess.run",
        return_value=_git_toplevel(repo.resolve()),
    ):
        policy.allow(str(repo))
    assert config.read_field("voice") == "fin"
    assert config.read_field("provider") == "elevenlabs"
    assert config.read_field("worker_repos") == f"['{repo.resolve()}']"


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (FileNotFoundError(2, "No such file", "git"), "git is not installed"),
        (subprocess.TimeoutExpired(["git"], 5), "git timed out"),
        (
            subprocess.CalledProcessError(128, ["git"], stderr="fatal: not a git repo"),
            "not a git repository top level",
        ),
    ],
)
def test_git_failures_are_told_apart_and_stderr_is_logged(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
    message: str,
) -> None:
    """M6: a missing git binary, a hang and a real non-repo are different."""
    repo = tmp_path / "repo"
    repo.mkdir()
    policy = WorkerRepoPolicy(ConfigStore(tmp_path / "config"))
    with (
        patch("punt_vox.daemon.workers.policy.subprocess.run", side_effect=failure),
        caplog.at_level(logging.WARNING, logger="punt_vox.daemon.workers.policy"),
        pytest.raises(ValueError, match=message),
    ):
        policy.allow(str(repo))
    if isinstance(failure, subprocess.CalledProcessError):
        assert any("fatal: not a git repo" in r.getMessage() for r in caplog.records)


def test_allow_edits_an_unfenced_file_in_place_when_it_holds_the_field(
    tmp_path: Path,
) -> None:
    """No fence at all is not a fault: the field is edited where it sits."""
    config, path = _global_config(tmp_path)
    prose = "prose with no fence above or below\n"
    path.write_bytes(('worker_repos: "[]"\n' + prose).encode())
    repo = tmp_path / "repo"
    repo.mkdir()
    policy = WorkerRepoPolicy(config)
    with patch(
        "punt_vox.daemon.workers.policy.subprocess.run",
        return_value=_git_toplevel(repo.resolve()),
    ):
        assert policy.allow(str(repo)) == (str(repo.resolve()),)
    assert path.read_text() == f"worker_repos: \"['{repo.resolve()}']\"\n" + prose


def test_allow_refuses_to_rebuild_an_unfenced_file_that_lacks_the_field(
    tmp_path: Path,
) -> None:
    """A checked write never rebuilds vox.md around one field."""
    config, path = _global_config(tmp_path)
    prose = "# notes\n\nprose with no fence and no field\n"
    path.write_bytes(prose.encode())
    repo = tmp_path / "repo"
    repo.mkdir()
    policy = WorkerRepoPolicy(config)
    with (
        patch(
            "punt_vox.daemon.workers.policy.subprocess.run",
            return_value=_git_toplevel(repo.resolve()),
        ),
        pytest.raises(OSError, match="no closing ---"),
    ):
        policy.allow(str(repo))
    assert path.read_bytes() == prose.encode()
    assert policy.repos() == ()


def test_allow_holds_the_file_lock_across_read_and_write(tmp_path: Path) -> None:
    """An allow that lands between our read and write waits; nothing is lost."""
    config = ConfigStore(tmp_path / "config")
    config.write_fields({"worker_repos": "['/a']"})
    policy = WorkerRepoPolicy(config)
    repo_a, repo_b = tmp_path / "a", tmp_path / "b"
    repo_a.mkdir()
    repo_b.mkdir()
    started: list[threading.Thread] = []
    done = threading.Event()
    real_eval = ast.literal_eval

    def rival() -> None:
        WorkerRepoPolicy(config).allow(str(repo_b))
        done.set()

    def eval_then_race(raw: str) -> object:
        # Only the first read starts the rival; its own read passes through.
        if not started:
            started.append(threading.Thread(target=rival))
            started[0].start()
            done.wait(2)
        return real_eval(raw)

    def git_toplevel(argv: list[str], **_kwargs: object) -> Mock:
        # ``patch`` swaps ``run`` on the one shared ``subprocess`` module, so
        # the rival must not patch it too: its exit would interleave with
        # this one and leave a Mock behind for every later test. One patch
        # answers both threads by the path git is asked about.
        return _git_toplevel(Path(argv[2]).resolve())

    with (
        patch("punt_vox.daemon.workers.allowlist.ast.literal_eval", eval_then_race),
        patch(
            "punt_vox.daemon.workers.policy.subprocess.run", side_effect=git_toplevel
        ),
    ):
        policy.allow(str(repo_a))
    started[0].join(10)
    assert policy.repos() == tuple(
        sorted(("/a", str(repo_a.resolve()), str(repo_b.resolve())))
    )


def test_disallow_removes_a_stored_relative_entry_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    """A hand-edited entry that does not validate is still removable by its text.

    Left in place it would block every strict read; disallow is the one
    lenient door out.
    """
    config = ConfigStore(tmp_path / "config")
    kept = tmp_path / "kept"
    config.write_fields({"worker_repos": repr(["relative/repo", str(kept)])})
    policy = WorkerRepoPolicy(config)
    with pytest.raises(ValueError, match="not absolute"):
        policy.repos()
    assert policy.disallow(RepoSpellings("relative/repo")) == (str(kept),)
    assert policy.repos() == (str(kept),)


def test_disallow_matches_a_stored_entry_by_resolved_path(tmp_path: Path) -> None:
    """A stored entry with a symlink or dot segment matches its resolved spelling."""
    config = ConfigStore(tmp_path / "config")
    repo = tmp_path / "repo"
    repo.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    config.write_fields(
        {"worker_repos": repr([str(alias), "   ", str(tmp_path / "x")])}
    )
    policy = WorkerRepoPolicy(config)
    assert policy.disallow(RepoSpellings(str(repo))) == ("   ", str(tmp_path / "x"))
    with pytest.raises(ValueError, match="not allowlisted"):
        policy.disallow(RepoSpellings(str(repo)))


def _stop_sequence(
    *,
    has_session: subprocess.CompletedProcess[str],
    pane: subprocess.CompletedProcess[str],
    kill: subprocess.CompletedProcess[str],
) -> list[subprocess.CompletedProcess[str]]:
    return [has_session, pane, kill]


def test_stop_raises_when_a_live_session_cannot_be_killed() -> None:
    """A pane that may still be live must never be reported stopped."""
    with (
        patch.object(
            TmuxWorkerProvider,
            "_run",
            side_effect=_stop_sequence(
                has_session=subprocess.CompletedProcess([], 0, "", ""),
                pane=subprocess.CompletedProcess([], 0, "123\n", ""),
                kill=subprocess.CompletedProcess(
                    [], 1, "", "server exited unexpectedly"
                ),
            ),
        ),
        patch("punt_vox.daemon.workers.tmux.os.getpgid", return_value=123),
        patch.object(TmuxProbe, "wait_for_exit") as finish,
        pytest.raises(RuntimeError, match=r"^Worker session could not be killed$"),
    ):
        TmuxWorkerProvider().stop("worker")
    finish.assert_not_called()


def test_stop_raises_when_the_pane_pid_cannot_be_read() -> None:
    with (
        patch.object(
            TmuxWorkerProvider,
            "_run",
            side_effect=[
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 1, "", "no current target"),
            ],
        ),
        pytest.raises(RuntimeError, match=r"^Worker session could not be killed$"),
    ):
        TmuxWorkerProvider().stop("worker")


def test_stop_raises_when_has_session_fails_for_another_reason() -> None:
    with (
        patch.object(
            TmuxWorkerProvider,
            "_run",
            side_effect=[
                subprocess.CompletedProcess(
                    [], 1, "", "error connecting to /tmp/tmux (Permission denied)"
                ),
            ],
        ),
        pytest.raises(RuntimeError, match="liveness probe"),
    ):
        TmuxWorkerProvider().stop("worker")


def test_stop_of_an_absent_session_is_a_no_op() -> None:
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[
            subprocess.CompletedProcess([], 1, "", "can't find session: worker"),
        ],
    ) as run:
        TmuxWorkerProvider().stop("worker")
    assert run.call_count == 1


@pytest.mark.parametrize("vanishes_at", ["pane", "kill"])
def test_stop_treats_a_session_vanishing_mid_stop_as_finished(
    vanishes_at: str,
) -> None:
    """Absence after has-session is a race, not a failed kill."""
    gone = subprocess.CompletedProcess([], 1, "", "no such session")
    results = [subprocess.CompletedProcess([], 0, "", "")]
    if vanishes_at == "kill":
        results.append(subprocess.CompletedProcess([], 0, "123\n", ""))
    results.append(gone)
    with (
        patch.object(TmuxWorkerProvider, "_run", side_effect=results),
        patch("punt_vox.daemon.workers.tmux.os.getpgid", return_value=123),
        patch.object(TmuxProbe, "wait_for_exit") as finish,
    ):
        TmuxWorkerProvider().stop("worker")
    assert finish.call_count == (1 if vanishes_at == "kill" else 0)


def test_stop_treats_a_server_that_exits_during_has_session_as_a_finished_stop() -> (
    None
):
    """tmux shuts down after its last session ends; the probe can lose that race."""
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[
            subprocess.CompletedProcess([], 1, "", "server exited unexpectedly\n")
        ],
    ) as run:
        TmuxWorkerProvider().stop("vox-gone")
    assert run.call_count == 1  # no pane read, no kill: the session is gone


def test_a_server_that_exits_during_has_session_is_not_a_live_session() -> None:
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[
            subprocess.CompletedProcess([], 1, "", "server exited unexpectedly\n")
        ],
    ):
        assert TmuxWorkerProvider().status("vox-gone") is False


def _gone(
    stderr: str = "server exited unexpectedly\n",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 1, "", stderr)


def test_stop_is_finished_when_the_server_exits_before_the_pane_read() -> None:
    """has-session saw the session; the last session then ended with the server."""
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[subprocess.CompletedProcess([], 0, "", ""), _gone()],
    ) as run:
        TmuxWorkerProvider().stop("vox-gone")
    assert run.call_count == 2  # no kill: nothing is left to kill


def test_status_is_false_when_the_server_exits_before_the_pane_read() -> None:
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[subprocess.CompletedProcess([], 0, "", ""), _gone()],
    ):
        assert TmuxWorkerProvider().status("vox-gone") is False


def test_stop_is_finished_when_the_server_exits_before_list_sessions() -> None:
    with patch.object(
        TmuxWorkerProvider,
        "_run",
        side_effect=[_gone("no current target"), _gone()],
    ) as run:
        TmuxWorkerProvider().stop("vox-gone")
    assert run.call_count == 2


def test_an_unrelated_pane_read_failure_still_raises() -> None:
    sequence = [subprocess.CompletedProcess([], 0, "", ""), _gone("server crashed")]
    with (
        patch.object(TmuxWorkerProvider, "_run", side_effect=sequence),
        pytest.raises(RuntimeError, match=r"^Worker session could not be killed$"),
    ):
        TmuxWorkerProvider().stop("vox-live")
    sequence = [subprocess.CompletedProcess([], 0, "", ""), _gone("server crashed")]
    with (
        patch.object(TmuxWorkerProvider, "_run", side_effect=sequence),
        pytest.raises(RuntimeError, match="liveness probe"),
    ):
        TmuxWorkerProvider().status("vox-live")

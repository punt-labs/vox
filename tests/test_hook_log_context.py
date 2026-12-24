"""Every log line a hook handler emits names the repo and the session."""

from __future__ import annotations

import copy
import inspect
import io
import json
import logging
import multiprocessing
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from _settings_daemon import InProcessSettingsDaemon
from typer.testing import CliRunner

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.hook_log_context import HookLogContext
from punt_vox.plugins.claude_code import hook_context_relay
from punt_vox.plugins.claude_code.hooks import hook_app

_SESSION = "sess-1234"

_PAYLOADS: dict[str, dict[str, object]] = {
    "stop": {"stop_hook_active": False},
    "subagent-stop": {},
    "notification": {
        "notification_type": "permission_prompt",
        "message": "Needs your attention",
    },
    "pre-compact": {},
    "user-prompt-submit": {},
    "vibe-nudge": {},
    "session-end": {},
    "subagent-start": {},
}


class _Stdin:
    def fileno(self) -> int:
        return 0


def _configured_repo(root: Path) -> Path:
    config_dir = root / ".punt-labs" / "vox"
    config_dir.mkdir(parents=True)
    (config_dir / "vox.md").write_text('---\nnotify: "c"\n---\n')
    return root


def _plain_repo(root: Path) -> Path:
    _configured_repo(root)
    (root / ".git").mkdir()
    return root


def _worktree(tmp_path: Path, repo: str, folder: str) -> Path:
    """Build a linked worktree *folder* of repo *repo* without running git."""
    main = tmp_path / repo
    gitdir = main / ".git" / "worktrees" / folder
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    work = _configured_repo(tmp_path / folder)
    (work / ".git").write_text(f"gitdir: {gitdir}\n")
    return work


def _install_like_configure(*, role: str, verbose: bool = False) -> None:
    """Stand in for configure_client_logging without touching real handlers."""
    del verbose
    if role == "hook":
        HookLogContext.install()


@pytest.fixture
def hook_log(
    caplog: pytest.LogCaptureFixture,
) -> Iterator[pytest.LogCaptureFixture]:
    """Capture every record while the hook entry point's logging setup runs."""
    factory = logging.getLogRecordFactory()
    with (
        patch(
            "punt_vox.core.logging_config.configure_client_logging",
            side_effect=_install_like_configure,
        ),
        patch("punt_vox.plugins.claude_code.hooks._make_client") as make_client,
        caplog.at_level(logging.DEBUG),
    ):
        make_client.return_value.chime.side_effect = None
        make_client.return_value.session_view = InProcessSettingsDaemon().session_view
        yield caplog
    logging.setLogRecordFactory(factory)
    HookLogContext.clear()


def _run(event: str, cwd: Path | None, payload: dict[str, object], *extra: str) -> str:
    fields: dict[str, object] = {**payload, "session_id": _SESSION}
    if cwd is not None:
        fields["cwd"] = str(cwd)
    return _run_raw(event, json.dumps(fields).encode(), *extra)


def _run_raw(event: str, body: bytes, *extra: str) -> str:
    fake_sys = SimpleNamespace(stdin=_Stdin(), executable=sys.executable)
    with (
        patch("punt_vox.plugins.claude_code.hooks._read_hook_bytes", return_value=body),
        patch("punt_vox.plugins.claude_code.hooks.sys", fake_sys),
    ):
        result = CliRunner().invoke(hook_app, [event, *extra])
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.parametrize("event", sorted(_PAYLOADS))
def test_every_record_names_repo_and_session(
    event: str, tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    repo = _plain_repo(tmp_path / "vox")
    # vibe-nudge logs only when voxd could not count the prompt, so force that.
    down = MagicMock()
    down.vibe_nudge.side_effect = VoxdConnectionError("down")
    down.session_view = InProcessSettingsDaemon().session_view
    with patch("punt_vox.plugins.claude_code.hooks._make_client", return_value=down):
        _run(event, repo, _PAYLOADS[event])
    messages = [
        r.getMessage() for r in hook_log.records if r.name.startswith("punt_vox")
    ]
    assert messages, f"{event} logged nothing"
    for message in messages:
        assert "vox" in message.split("]")[0], message
        assert _SESSION in message.split("]")[0], message


def test_worktree_logs_the_repo_name_not_the_folder(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    work = _worktree(tmp_path, "vox", "feature-xyz")
    _run("stop", work, _PAYLOADS["stop"])
    messages = [
        r.getMessage() for r in hook_log.records if r.name.startswith("punt_vox")
    ]
    assert messages
    for message in messages:
        assert "repo=vox " in message, message
        assert "feature-xyz" not in message, message


def test_percent_in_context_does_not_break_formatting(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    repo = _plain_repo(tmp_path / "100%done")
    _run("stop", repo, _PAYLOADS["stop"])
    messages = [
        r.getMessage() for r in hook_log.records if r.name.startswith("punt_vox")
    ]
    assert messages
    assert all("repo=100%done" in m for m in messages)


def test_percent_in_context_survives_a_message_with_args(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    repo = _plain_repo(tmp_path / "100%done")
    _run("notification", repo, _PAYLOADS["notification"])
    typed = [
        m for r in hook_log.records if "type=permission_prompt" in (m := r.getMessage())
    ]
    assert typed
    assert all(m.startswith("[repo=100%done ") for m in typed)


def _records(log: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in log.records if r.name.startswith("punt_vox")]


# -- bind is total ----------------------------------------------------------


@pytest.mark.parametrize("failure", [PermissionError("denied"), ValueError("nul")])
def test_bind_survives_a_failing_lookup(
    failure: Exception, tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    repo = _plain_repo(tmp_path / "vox")
    with patch("punt_vox.core.hook_log_context.find_repo_name", side_effect=failure):
        _run("stop", repo, _PAYLOADS["stop"])
    messages = _records(hook_log)
    assert any("lookup failed" in m and type(failure).__name__ in m for m in messages)
    assert all(m.startswith("[repo=unknown ") for m in messages)
    assert not any("denied" in m or "nul" in m for m in messages)


def test_dangling_worktree_logs_the_cause_and_no_guess(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    work = _worktree(tmp_path, "vox", "feature-xyz")
    (tmp_path / "vox" / ".git" / "worktrees" / "feature-xyz" / "commondir").unlink()
    (tmp_path / "vox" / ".git" / "worktrees" / "feature-xyz").rmdir()
    _run("stop", work, _PAYLOADS["stop"])
    messages = _records(hook_log)
    assert any("gitdir missing" in m for m in messages)
    assert all(m.startswith("[repo=unknown ") for m in messages)
    assert not any("feature-xyz" in m.split("]")[0] for m in messages)


def test_nul_in_cwd_exits_zero_through_the_real_entry_point(tmp_path: Path) -> None:
    body = json.dumps({"cwd": "a\x00b", "session_id": _SESSION})
    # /tmp has no vox config above it, so the hook stays silent after logging.
    with tempfile.TemporaryDirectory(dir="/tmp") as quiet:
        result = subprocess.run(
            [sys.executable, "-m", "punt_vox", "hook", "pre-compact"],
            input=body,
            text=True,
            capture_output=True,
            cwd=quiet,
            env={**os.environ, "HOME": str(tmp_path)},
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


# -- no cwd, no guess -------------------------------------------------------


@pytest.mark.parametrize("cwd_field", [None, "a\x00b", 123])
def test_absent_or_malformed_cwd_logs_unknown_not_the_process_repo(
    cwd_field: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hook_log: pytest.LogCaptureFixture,
) -> None:
    process_repo = _plain_repo(tmp_path / "vox")
    monkeypatch.chdir(process_repo)
    fields: dict[str, object] = {"session_id": _SESSION, "stop_hook_active": False}
    if cwd_field is not None:
        fields["cwd"] = cwd_field
    _run_raw("stop", json.dumps(fields).encode())
    messages = _records(hook_log)
    assert messages
    assert all(m.startswith("[repo=unknown ") for m in messages)


# -- messages before the payload, non-object payloads -----------------------


def test_malformed_json_line_is_marked_unknown(
    hook_log: pytest.LogCaptureFixture,
) -> None:
    _run_raw("pre-compact", b"not json")
    malformed = [m for m in _records(hook_log) if "malformed JSON" in m]
    assert malformed
    assert all(m.startswith("[repo=unknown session=unknown] ") for m in malformed)


@pytest.mark.parametrize(("body", "kind"), [(b"[]", "list"), (b'"x"', "str")])
def test_non_object_json_warns_with_the_type_only(
    body: bytes, kind: str, hook_log: pytest.LogCaptureFixture
) -> None:
    _run_raw("pre-compact", body)
    found = [m for m in _records(hook_log) if "not an object" in m]
    assert found
    assert all(kind in m and '"x"' not in m for m in found)


# -- one bind per process, no leaks ------------------------------------------


def test_a_second_bind_is_visible(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    repo = _plain_repo(tmp_path / "vox")
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(repo), "session_id": "one"})
    HookLogContext.bind({"cwd": str(repo), "session_id": "two"})
    assert any("bound twice" in m for m in _records(hook_log))


def test_leak_setup_binds_and_installs(tmp_path: Path) -> None:
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(_plain_repo(tmp_path / "vox")), "session_id": "s"})


def test_leak_check_finds_a_clean_process() -> None:
    # Runs after the test above: the conftest fixture must have undone it.
    assert type(logging.getLogRecordFactory()).__name__ != "_PrefixingFactory"
    assert "VOX_HOOK_REPO" not in os.environ
    probe = logging.LogRecord("x", logging.INFO, "f", 1, "plain", None, None)
    assert probe.getMessage() == "plain"


def test_non_string_messages_carry_the_prefix(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(_plain_repo(tmp_path / "vox")), "session_id": "s"})
    logging.getLogger("punt_vox.probe").warning(ValueError("boom"))
    assert "[repo=vox session=s] boom" in _records(hook_log)


# -- detached children --------------------------------------------------------


def test_parent_exports_its_context_for_children(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    seen: dict[str, str] = {}

    def capture(*_: object) -> None:
        seen["repo"] = os.environ["VOX_HOOK_REPO"]
        seen["session"] = os.environ["VOX_HOOK_SESSION"]

    with patch(
        "punt_vox.plugins.claude_code.hooks.SessionHooks.stop", side_effect=capture
    ):
        _run("stop", _plain_repo(tmp_path / "vox"), _PAYLOADS["stop"])
    assert seen == {"repo": "vox", "session": _SESSION}


def test_chime_child_warning_carries_the_parent_context(
    monkeypatch: pytest.MonkeyPatch, hook_log: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("VOX_HOOK_REPO", "vox")
    monkeypatch.setenv("VOX_HOOK_SESSION", _SESSION)
    with patch(
        "punt_vox.plugins.claude_code.hooks._make_client",
        side_effect=VoxdConnectionError("refused"),
    ):
        _run_raw("_chime", b"", "done")
    skipped = [m for m in _records(hook_log) if "skipping chime" in m]
    assert skipped
    assert all(m.startswith(f"[repo=vox session={_SESSION}] ") for m in skipped)


def test_relay_child_warning_carries_the_parent_context(
    monkeypatch: pytest.MonkeyPatch, hook_log: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("VOX_HOOK_REPO", "vox")
    monkeypatch.setenv("VOX_HOOK_SESSION", _SESSION)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"hook_event_name": "Stop"}'))
    with (
        patch(
            "punt_vox.plugins.claude_code.hook_context_relay.configure_client_logging",
            side_effect=_install_like_configure,
        ),
        patch(
            "punt_vox.plugins.claude_code.hook_context_relay.HookContextClient.send_event",
            side_effect=VoxdConnectionError("refused"),
        ),
    ):
        assert hook_context_relay.main() == 1
    failed = [m for m in _records(hook_log) if "delivery failed" in m]
    assert failed
    assert all(m.startswith(f"[repo=vox session={_SESSION}] ") for m in failed)


# -- one repo-name function ---------------------------------------------------


def test_stop_in_a_worktree_speaks_the_repository_name(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    work = _worktree(tmp_path, "vox", "feature-xyz")
    output = _run("stop", work, _PAYLOADS["stop"])
    reason = str(json.loads(output)["reason"])
    assert reason.startswith("vox. ")


# -- round 3 -------------------------------------------------------------------


class _Unprintable:
    def __str__(self) -> str:
        raise RuntimeError("boom")


def test_an_unprintable_message_object_never_raises_from_the_logger(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(_plain_repo(tmp_path / "vox")), "session_id": "s"})
    # pytest's handler re-raises; use a stock handler, which reports the error
    # under Handler.handleError and lets the caller carry on.
    probe = logging.getLogger("punt_vox.unprintable")
    probe.propagate = False
    probe.addHandler(logging.StreamHandler(io.StringIO()))
    try:
        probe.warning(_Unprintable())
    finally:
        probe.handlers.clear()
        probe.propagate = True


def test_the_record_factory_constructor_returns_self() -> None:
    HookLogContext.install()
    factory = type(logging.getLogRecordFactory())
    assert inspect.signature(factory.__new__).return_annotation == "Self"


def test_a_new_thread_logs_with_the_bound_context(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(_plain_repo(tmp_path / "vox")), "session_id": "s"})
    worker = threading.Thread(
        target=lambda: logging.getLogger("punt_vox.probe").warning("from a thread")
    )
    worker.start()
    worker.join()
    assert "[repo=vox session=s] from a thread" in _records(hook_log)


def test_a_long_escaped_repo_name_survives_the_child_round_trip(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    emoji = "\U0001f600" * 21  # escapes to 210 characters, over the old 200 cap
    HookLogContext.install()
    HookLogContext.bind({"cwd": str(_plain_repo(tmp_path / emoji)), "session_id": "s"})
    HookLogContext.install()  # the child path: adopt what the parent exported
    logging.getLogger("punt_vox.probe").warning("child line")
    child = [m for m in _records(hook_log) if m.endswith("child line")]
    assert child
    assert child[-1].startswith("[repo=" + "\\U0001f600" * 21)


def test_a_dangling_commondir_symlink_logs_the_cause_and_unknown(
    tmp_path: Path, hook_log: pytest.LogCaptureFixture
) -> None:
    work = _worktree(tmp_path, "vox", "feature-xyz")
    marker = tmp_path / "vox" / ".git" / "worktrees" / "feature-xyz" / "commondir"
    marker.unlink()
    marker.symlink_to(tmp_path / "nowhere")
    _run("stop", work, _PAYLOADS["stop"])
    messages = _records(hook_log)
    assert any("commondir unreadable" in m for m in messages)
    assert all(m.startswith("[repo=unknown ") for m in messages)


def _record_with_an_object_message() -> logging.LogRecord:
    HookLogContext.install()
    HookLogContext.bind({"session_id": "s"})
    return logging.getLogRecordFactory()(
        "punt_vox.probe", logging.INFO, "f", 1, ValueError("boom"), None, None
    )


def test_a_record_with_an_object_message_survives_deepcopy_and_copy() -> None:
    record = _record_with_an_object_message()
    expected = "[repo=unknown session=s] boom"
    assert record.getMessage() == expected
    assert copy.deepcopy(record).getMessage() == expected
    assert copy.copy(record).getMessage() == expected


def test_a_record_with_an_object_message_survives_a_pickle_round_trip() -> None:
    record = _record_with_an_object_message()
    # A Pipe pickles on send and unpickles on receive: a real round trip.
    sender, receiver = multiprocessing.Pipe()
    sender.send(record)
    restored: logging.LogRecord = receiver.recv()
    sender.close()
    receiver.close()
    assert restored.getMessage() == "[repo=unknown session=s] boom"


def test_the_prefixed_message_repr_names_its_parts() -> None:
    text = repr(_record_with_an_object_message().msg)
    assert "_PrefixedMessage" in text
    assert "boom" in text

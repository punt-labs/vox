"""Tests for bare ``vox call``: a thin client of voxd's call RPCs."""

from __future__ import annotations

import json
import os
import signal
from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from click import unstyle
from typer.testing import CliRunner

from punt_vox.cli.call import CallCli
from punt_vox.cli.commands.voice_call_detach import CallDetach, DetachSignalError
from punt_vox.cli.commands.voice_call_follow import CallFollower
from punt_vox.cli.commands.voice_call_seal import SealWait
from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.client.daemon_control import DaemonControl
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
    VoxdRejectionError,
)
from punt_vox.daemon.voice_agent.wire import REQUEST_TIMEOUT_S
from punt_vox.daemon.voice_call.boss_tools import BossTools

runner = CliRunner(env={"COLUMNS": "200"})
_FOLLOW = "punt_vox.cli.commands.voice_call_follow"

_LIVE: dict[str, object] = {
    "state": "live",
    "call_id": "first",
    "transcript": [],
    "tool_calls": [],
    "trace": "/scratch/call-trace.jsonl",
}
_ENDED: dict[str, object] = {
    "state": "ended",
    "call_id": "first",
    "transcript": [
        {"role": "user", "text": "Add a greeting to the demo repo."},
        {"role": "agent", "text": "Started a worker on demo."},
    ],
    "tool_calls": [{"tool": "start_worker", "arguments": {"repo": "demo"}}],
    "trace": "/scratch/call-trace.jsonl",
}


class _Voxd:
    """A scripted voxd: each reply is the next of *statuses*; the last repeats."""

    def __init__(self, *statuses: object) -> None:
        self.statuses: list[object] = list(statuses)
        self.sent: list[tuple[str, dict[str, object]]] = []

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        self.sent.append((operation, fields))
        if len(self.statuses) > 1:
            return self.statuses.pop(0)
        return self.statuses[0]


@pytest.fixture
def no_poll_delay() -> Iterator[None]:
    with patch(
        "punt_vox.cli.commands.voice_call_follow.asyncio.sleep", new_callable=AsyncMock
    ):
        yield


def _voxd(voxd: _Voxd) -> AbstractContextManager[object]:
    return patch.object(DaemonControl, "request", side_effect=voxd.request)


def _script(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "greet.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_call_start_no_longer_routes_to_the_pi_agent() -> None:
    with patch.object(DaemonControl, "request", new_callable=AsyncMock) as rpc:
        result = runner.invoke(CallCli().build_app(), ["start", "--context", "-"])

    assert result.exit_code == 2, result.output
    assert "No such command 'start'" in unstyle(result.output)
    rpc.assert_not_awaited()


@pytest.mark.parametrize("state", ["idle", "ended"])
def test_call_teardown_requests_explicit_agent_deletion(state: str) -> None:
    voxd = _Voxd({"state": state})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["teardown"])

    assert result.exit_code == 0, result.output
    assert voxd.sent == [("teardown", {})]
    assert "provision a new agent" in result.output


def test_call_teardown_that_leaves_resources_behind_exits_one_naming_them() -> None:
    leftover = VoxdProtocolError("tool tool_a: lacks this host's marker; not deleted")
    with patch.object(DaemonControl, "request", side_effect=leftover):
        result = CliRunner(env={"COLUMNS": "200"}).invoke(
            CallCli().build_app(), ["teardown"]
        )
    assert result.exit_code == 1
    assert "tool tool_a: lacks this host's marker" in result.output
    assert "provision a new agent" not in result.output


def test_call_teardown_wait_covers_a_full_catalog_of_slow_deletes() -> None:
    """Each resource costs an ownership read and a delete, each up to the limit."""
    resources = 1 + len(BossTools.CATALOG)
    worst_case_s = resources * 2 * REQUEST_TIMEOUT_S
    with patch.object(DaemonControl, "request", return_value={"state": "idle"}) as rpc:
        result = runner.invoke(CallCli().build_app(), ["teardown"])
    assert result.exit_code == 0, result.output
    assert rpc.await_args is not None
    assert rpc.await_args.kwargs["timeout"] > worst_case_s


def test_call_teardown_allows_the_serial_provider_deletion_budget() -> None:
    with patch.object(DaemonControl, "request", return_value={"state": "idle"}) as rpc:
        result = runner.invoke(CallCli().build_app(), ["teardown"])

    assert result.exit_code == 0, result.output
    assert rpc.await_args is not None
    assert rpc.await_args.kwargs["timeout"] >= 75


@pytest.mark.usefixtures("no_poll_delay")
def test_bare_call_with_a_script_starts_follows_and_reports(tmp_path: Path) -> None:
    script = _script(tmp_path, '{"pcm_path": "greet.pcm", "pause_s": 2}', "")
    voxd = _Voxd(_LIVE, _LIVE, _ENDED)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--script", str(script)])
    assert result.exit_code == 0, result.output
    operation, fields = voxd.sent[0]
    assert operation == "start"
    assert UUID(str(fields.pop("call_id"))).version == 4
    assert fields == {
        "script": [{"pcm_path": str(tmp_path / "greet.pcm"), "pause_s": 2}]
    }
    assert [op for op, _ in voxd.sent[1:]] == ["status", "status"]
    assert "call live | 0 tool calls" in result.output
    assert "agent: Started a worker on demo." in result.output
    assert "tool: start_worker({'repo': 'demo'}) -> ok" in result.output
    assert "trace: /scratch/call-trace.jsonl" in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_bare_call_without_a_script_starts_a_mic_call() -> None:
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert [op for op, _ in voxd.sent] == ["start"]
    assert set(voxd.sent[0][1]) == {"call_id"}


@pytest.mark.usefixtures("no_poll_delay")
def test_a_call_placed_inside_a_session_sends_the_session_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1234")
    voxd = _Voxd({**_ENDED, "context": "session"})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--headset"])
    assert result.exit_code == 0, result.output
    assert voxd.sent[0][1]["session_id"] == "session-1234"


@pytest.mark.parametrize("origin", ["pi:" + "x" * 253, "opencode:ses_123"])
def test_explicit_call_origin_overrides_claude(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "other-session")
    voxd = _Voxd({**_ENDED, "context": "session"})
    with _voxd(voxd):
        args = ["--session", origin, "--headset"]
        result = runner.invoke(CallCli().build_app(), args)
    assert result.exit_code == 0, result.output
    assert voxd.sent[0][1]["session_id"] == origin
    assert os.environ["CLAUDE_CODE_SESSION_ID"] == "other-session"


@pytest.mark.parametrize(
    "args",
    [
        ["--session", ""],
        ["--session", "   "],
        ["--session", "pi:"],
        ["--session", "opencode:  "],
        ["--session", "pi:trailing "],
        ["--session", "bare"],
        ["--session", "other:id"],
        ["--session", "pi:" + "x" * 254],
        ["--session", "pi:a", "--session", "opencode:b"],
        ["--session", "pi:a", "status"],
        ["--session", "pi:a", "stop"],
        ["--session", "pi:a", "context", "--session", "other"],
    ],
)
def test_invalid_launch_origin_never_falls_back_or_dispatches(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "other-session")
    voxd = _Voxd(_ENDED)
    with _voxd(voxd), patch("punt_vox.cli.call.HookContextClient.snapshot") as snapshot:
        result = runner.invoke(CallCli().build_app(), args)
    assert result.exit_code == 2, result.output
    assert "--session" in unstyle(result.output)
    assert not voxd.sent
    snapshot.assert_not_called()


@pytest.mark.usefixtures("no_poll_delay")
@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_call_outside_a_session_sends_no_session_id(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is not None:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", value)
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--headset"])
    assert result.exit_code == 0, result.output
    assert "session_id" not in voxd.sent[0][1]


@pytest.mark.parametrize(("flag", "mode"), [("--headset", "headset"), ("--aec", "aec")])
def test_bare_call_forwards_echo_declaration(flag: str, mode: str) -> None:
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), [flag])

    assert result.exit_code == 0, result.output
    assert [op for op, _ in voxd.sent] == ["start"]
    assert voxd.sent[0][1]["echo_control"] == mode
    bad = runner.invoke(CallCli().build_app(), [flag, "status"])
    assert bad.exit_code == 2
    assert "applies only to bare" in bad.output


def test_a_failed_call_exits_one_with_its_error() -> None:
    failed: dict[str, object] = {**_ENDED, "state": "failed", "error": "ConvAI refused"}
    voxd = _Voxd(failed)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert "error: ConvAI refused" in result.output


@pytest.mark.parametrize(
    "failure",
    [VoxdRejectionError("a call is already active"), VoxdRefusedError("down")],
)
def test_a_refusing_or_absent_voxd_exits_one(failure: Exception) -> None:
    with patch.object(DaemonControl, "request", side_effect=failure):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert f"Call unavailable: {failure}" in result.output


def test_ctrl_c_while_following_leaves_the_call_live() -> None:
    voxd = _Voxd(_LIVE)

    async def follow(
        _self: CallFollower, _view: CallStatusView, _detach: CallDetach
    ) -> CallStatusView:
        raise KeyboardInterrupt

    with _voxd(voxd), patch.object(CallFollower, "follow", follow):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 130, result.output
    assert [op for op, _ in voxd.sent] == ["start"]
    assert _still_live_lines(result.output) == 1, result.output
    assert "`vox call status`" in result.output
    assert "`vox call stop`" in result.output


@pytest.mark.parametrize(
    ("number", "name"), [(signal.SIGTERM, "SIGTERM"), (signal.SIGHUP, "SIGHUP")]
)
def test_a_stop_signal_while_following_leaves_the_call_live(
    number: signal.Signals, name: str
) -> None:
    voxd = _Voxd(_LIVE)

    async def follow(
        _self: CallFollower, _view: CallStatusView, _detach: CallDetach
    ) -> CallStatusView:
        raise DetachSignalError(number)

    with _voxd(voxd), patch.object(CallFollower, "follow", follow):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 128 + number, result.output
    assert [op for op, _ in voxd.sent] == ["start"]
    assert _still_live_lines(result.output) == 1, result.output
    assert name in result.output


def _still_live_lines(output: str) -> int:
    return sum("is still live in voxd" in line for line in output.splitlines())


def test_ctrl_c_while_the_call_starts_hangs_it_up() -> None:
    request = AsyncMock(side_effect=[KeyboardInterrupt, _ENDED])
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert [c.args[0] for c in request.call_args_list] == [
        "start",
        "stop",
    ]
    start, stop = request.await_args_list
    assert stop.kwargs["call_id"] == start.kwargs["call_id"]
    assert UUID(start.kwargs["call_id"]).version == 4
    assert "agent: Started a worker on demo." in result.output


def test_a_hangup_voxd_refuses_exits_one() -> None:
    request = AsyncMock(side_effect=[KeyboardInterrupt, VoxdConnectionError("down")])
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert "Could not hang up: down; run `vox call status`." in result.output


def test_status_with_voxd_down_exits_one() -> None:
    with patch.object(
        DaemonControl, "request", side_effect=VoxdConnectionError("down")
    ):
        result = runner.invoke(CallCli().build_app(), ["status"])
    assert result.exit_code == 1
    assert "Call unavailable: down" in result.output


def test_stop_hangs_up_the_running_call() -> None:
    voxd = _Voxd(_LIVE)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["stop"])
    assert result.exit_code == 0, result.output
    assert voxd.sent == [
        ("status", {}),
        ("stop", {"call_id": _LIVE["call_id"]}),
    ]
    assert "Stopping the call." in result.output


def test_stop_does_not_send_hangup_when_no_call_is_active() -> None:
    voxd = _Voxd({"state": "idle"})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["stop"])

    assert result.exit_code == 2, result.output
    assert "no call is active" in result.output
    assert voxd.sent == [("status", {})]


def test_stop_refuses_a_live_call_without_an_id() -> None:
    voxd = _Voxd({"state": "live"})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["stop"])

    assert result.exit_code == 1, result.output
    assert "Missing call ID in voxd status" in result.output
    assert voxd.sent == [("status", {})]


def test_stop_does_not_retry_when_the_call_was_replaced() -> None:
    request = AsyncMock(
        side_effect=[
            _LIVE,
            VoxdProtocolError("the requested call is no longer current"),
        ]
    )
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), ["stop"])
    assert result.exit_code == 1
    assert "Call unavailable: the requested call is no longer current" in result.output
    assert [item.args[0] for item in request.await_args_list] == [
        "status",
        "stop",
    ]
    assert request.await_args_list[1].kwargs["call_id"] == _LIVE["call_id"]


def test_status_prints_the_line_and_transcript() -> None:
    with _voxd(_Voxd(_ENDED)):
        result = runner.invoke(CallCli().build_app(), ["status"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[0] == (
        "call ended | 1 tool calls | agent: Started a worker on demo."
    )
    assert "user: Add a greeting to the demo repo." in result.output


@pytest.mark.parametrize("who", ["agent", "peer", "caller"])
def test_status_names_who_ended_the_call(who: str) -> None:
    """The human view says who ended the call, on the line and in the report."""
    with _voxd(_Voxd({**_ENDED, "ended_by": who})):
        result = runner.invoke(CallCli().build_app(), ["status"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == (
        f"call ended by {who} | 1 tool calls | agent: Started a worker on demo."
    )
    assert f"ended by {who}" in lines[1:]
    assert lines.index(f"ended by {who}") > lines.index(
        "tool: start_worker({'repo': 'demo'}) -> ok"
    )


def test_a_live_call_does_not_name_who_will_end_it() -> None:
    """The agent's end_call is recorded while the call is live; the view waits.

    Between the acknowledgement and the provider's close the status carries
    ended_by with the state still live, and the person sees only the live
    state until the call has actually ended.
    """
    live = CallStatusView({**_LIVE, "ended_by": "agent"})
    assert live.ended_by == ""
    assert live.line() == "call live | 0 tool calls"
    assert not [line for line in live.report() if line.startswith("ended by")]
    ended = CallStatusView({**_LIVE, "state": "ended", "ended_by": "agent"})
    assert ended.ended_by == "agent"
    assert ended.line() == "call ended by agent | 0 tool calls"
    assert "ended by agent" in ended.report()


def test_a_failed_call_names_nobody_as_who_ended_it() -> None:
    view = CallStatusView(
        {**_ENDED, "state": "failed", "ended_by": None, "error": "boom"}
    )
    assert view.ended_by == ""
    assert view.line().startswith("call failed | 1 tool calls | ")
    assert view.report()[-2:] == ["error: boom", "trace: /scratch/call-trace.jsonl"]
    assert not [line for line in view.report() if line.startswith("ended by")]


@pytest.mark.parametrize("state", ["idle", "live"])
def test_status_displays_a_reply_without_a_call_id(state: str) -> None:
    voxd = _Voxd({"state": state})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["status"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"call {state} | 0 tool calls"
    assert voxd.sent == [("status", {})]


def test_display_status_still_refuses_a_malformed_id() -> None:
    with _voxd(_Voxd({**_LIVE, "call_id": " "})):
        result = runner.invoke(CallCli().build_app(), ["status"])

    assert result.exit_code == 1, result.output
    assert "Invalid call ID" in result.output


def test_script_before_a_subcommand_is_a_usage_error(tmp_path: Path) -> None:
    script = _script(tmp_path, '{"pcm_path": "a.pcm"}')
    result = runner.invoke(CallCli().build_app(), ["--script", str(script), "status"])
    assert result.exit_code == 2
    assert "applies only to bare `vox call`" in result.output


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("{not json", "line 1: Expecting property name"),
        ('{"pause_s": 1}', 'line 1: expected {"pcm_path": ...}'),
        ('["a.pcm"]', 'line 1: expected {"pcm_path": ...}'),
    ],
)
def test_malformed_script_lines_are_usage_errors(
    tmp_path: Path, line: str, message: str
) -> None:
    script = _script(tmp_path, line)
    with patch.object(DaemonControl, "request") as request:
        result = runner.invoke(CallCli().build_app(), ["--script", str(script)])
    assert result.exit_code == 2
    assert message in result.output
    request.assert_not_called()


def test_an_absolute_pcm_path_is_kept(tmp_path: Path) -> None:
    pcm = tmp_path / "elsewhere" / "turn.pcm"
    script = _script(tmp_path, json.dumps({"pcm_path": str(pcm)}))
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        runner.invoke(CallCli().build_app(), ["--script", str(script)])
    assert voxd.sent[0][1]["script"] == [{"pcm_path": str(pcm)}]


def test_an_unreadable_script_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(
        CallCli().build_app(), ["--script", str(tmp_path / "missing.jsonl")]
    )
    assert result.exit_code == 2
    assert "Cannot read --script file" in unstyle(result.output)


def test_a_non_utf8_script_is_a_usage_error(tmp_path: Path) -> None:
    script = tmp_path / "greet.jsonl"
    script.write_bytes(b"\xffnot-json\n")
    with patch.object(DaemonControl, "request") as request:
        result = runner.invoke(CallCli().build_app(), ["--script", str(script)])
    assert result.exit_code == 2, result.output
    assert "save it as UTF-8" in " ".join(unstyle(result.output).split())
    request.assert_not_called()


def test_the_status_line_truncates_long_turns() -> None:
    status: dict[str, object] = {
        **_LIVE,
        "transcript": [{"role": "agent", "text": "word " * 40}],
    }
    view = CallStatusView(status)
    line = view.line()
    assert line.startswith("call live | 0 tool calls | agent: word word")
    assert line.endswith("...")
    assert len(line.split("agent: ", 1)[1]) == 72


@pytest.mark.parametrize(
    "status",
    [None, {}, {"state": "stopping"}, {**_LIVE, "call_id": 1}],
)
def test_an_unreadable_status_is_a_protocol_error(status: object) -> None:
    with pytest.raises(VoxdProtocolError):
        CallStatusView(status)


def _lost_then(*replies: object) -> tuple[_Voxd, AbstractContextManager[object]]:
    """Return a voxd that answers the start, then each of *replies* in turn.

    A reply that is an exception is raised, so a test scripts a lost status
    and the single probe that follows it.
    """
    voxd = _Voxd(_LIVE, *replies)
    placed: list[object] = []

    async def request(operation: str, *, timeout: float, **fields: object) -> object:
        reply = await voxd.request(operation, timeout=timeout, **fields)
        if operation == "start":
            placed.append(fields["call_id"])
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, dict) and "call_id" in reply:
            # voxd's status carries the ID the client placed the call under.
            return {**reply, "call_id": placed[0]}
        return reply

    return voxd, patch.object(DaemonControl, "request", side_effect=request)


@pytest.mark.usefixtures("no_poll_delay")
def test_a_lost_status_with_the_call_still_live_says_so_and_exits_three() -> None:
    voxd, patched = _lost_then(VoxdConnectionError("voxd restarted"), _LIVE)
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 3, result.output
    assert [op for op, _ in voxd.sent] == ["start", "status", "status"]
    assert _still_live_lines(result.output) == 1, result.output
    assert "status lost" in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_a_lost_status_with_a_refusing_voxd_says_the_call_is_gone() -> None:
    _, patched = _lost_then(
        VoxdConnectionError("voxd restarted"), VoxdRefusedError("nothing listens")
    )
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 3, result.output
    assert "voxd is unreachable" in result.output
    assert _still_live_lines(result.output) == 0, result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_a_lost_status_with_a_dropped_probe_does_not_say_the_call_is_gone() -> None:
    _, patched = _lost_then(
        VoxdConnectionError("voxd restarted"), VoxdConnectionError("handshake rejected")
    )
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 3, result.output
    assert "status unavailable; the call may still be live" in result.output
    assert "`vox call status`" in result.output
    assert "`vox call stop`" in result.output
    assert "is gone" not in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_a_lost_status_with_an_unreadable_probe_says_the_call_may_be_live() -> None:
    _, patched = _lost_then(
        VoxdConnectionError("voxd restarted"), {"state": "stopping"}
    )
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 3, result.output
    assert "status lost; the call may still be live" in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_a_lost_status_that_the_probe_finds_ended_reports_the_end() -> None:
    _, patched = _lost_then(VoxdConnectionError("voxd restarted"), _ENDED)
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert "agent: Started a worker on demo." in result.output
    assert _still_live_lines(result.output) == 0, result.output


@pytest.mark.parametrize(
    ("number", "name"), [(signal.SIGTERM, "SIGTERM"), (signal.SIGHUP, "SIGHUP")]
)
def test_a_stop_signal_while_the_call_starts_leaves_it_with_its_echoed_id(
    number: signal.Signals, name: str
) -> None:
    placed: list[object] = []

    async def request(operation: str, *, timeout: float, **fields: object) -> object:
        del timeout
        if operation == "start":
            placed.append(fields["call_id"])
            raise DetachSignalError(number)
        return {**_LIVE, "call_id": placed[0]}

    with patch.object(DaemonControl, "request", side_effect=request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 128 + number, result.output
    assert f"call: {placed[0]}" in result.output
    assert _still_live_lines(result.output) == 1, result.output
    assert f"call {placed[0]} is still live" in result.output
    assert name in result.output


def test_a_stop_signal_while_the_call_starts_claims_nothing_from_an_idle_voxd() -> None:
    """voxd may not have registered the call yet: an idle voxd is no answer."""
    answer: dict[str, object] = {"state": "idle"}
    placed: list[object] = []

    async def request(operation: str, *, timeout: float, **fields: object) -> object:
        del timeout
        if operation == "start":
            placed.append(fields["call_id"])
            raise DetachSignalError(signal.SIGTERM)
        return answer

    with patch.object(DaemonControl, "request", side_effect=request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 128 + signal.SIGTERM, result.output
    assert f"call {placed[0]} was being placed when this CLI exited" in result.output
    assert "`vox call status` to check it, `vox call stop` to end it" in result.output
    assert _still_live_lines(result.output) == 0, result.output
    assert "does not report" not in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_a_stop_signal_after_the_call_ended_reports_the_end_not_a_live_call() -> None:
    """The follower saw the end and was waiting for the handoff to seal."""
    voxd = _Voxd(_LIVE, _ENDED)

    async def sealing(
        _self: SealWait, _control: object, _view: CallStatusView
    ) -> CallStatusView:
        raise DetachSignalError(signal.SIGTERM)

    with _voxd(voxd), patch.object(SealWait, "ended", sealing):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert "agent: Started a worker on demo." in result.output
    assert _still_live_lines(result.output) == 0, result.output


@pytest.mark.parametrize(
    ("second", "code", "word"),
    [
        (DetachSignalError(signal.SIGTERM), 128 + signal.SIGTERM, "SIGTERM"),
        (KeyboardInterrupt(), 130, "interrupted"),
    ],
)
@pytest.mark.usefixtures("no_poll_delay")
def test_a_second_signal_during_the_recovery_probe_still_says_the_call_may_be_live(
    second: BaseException, code: int, word: str
) -> None:
    _, patched = _lost_then(VoxdConnectionError("voxd restarted"), second)
    with patched:
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == code, result.output
    assert "the call may still be live" in result.output
    assert word in result.output


def test_one_event_loop_runs_the_start_and_the_follow() -> None:
    """A signal between the start reply and the follow has no unguarded gap."""
    voxd = _Voxd(_LIVE, _ENDED)
    with (
        _voxd(voxd),
        patch.object(CallFollower, "run", side_effect=CallFollower.run) as run,
    ):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert run.call_count == 1


def test_a_stop_signal_arriving_as_the_start_is_accepted_leaves_the_call_live() -> None:
    async def request(operation: str, *, timeout: float, **fields: object) -> object:
        del timeout, fields
        if operation == "start":
            os.kill(os.getpid(), signal.SIGTERM)  # Lands as the reply is returned.
        return _LIVE

    with patch.object(DaemonControl, "request", side_effect=request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 128 + signal.SIGTERM, result.output
    assert _still_live_lines(result.output) == 1, result.output


def test_the_help_states_the_rule_for_leaving_a_call_and_the_clock() -> None:
    result = runner.invoke(CallCli().build_app(), ["--help"])
    text = " ".join(unstyle(result.output).split())
    assert "clock starts when voxd launches the call" in text, text
    assert "including the time to connect" in text, text
    assert "Ctrl-C while the call is being placed hangs it up" in text, text
    assert "SIGTERM" in text
    assert "to check it" in text


def test_a_call_that_failed_to_connect_reports_its_trace() -> None:
    failed = {
        **_ENDED,
        "state": "failed",
        "error": "no agent",
        "trace": "/scratch/t.jsonl",
    }
    request = AsyncMock(return_value=failed)
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert "Call unavailable" in result.output
    assert "error: no agent" in result.output
    assert "trace: /scratch/t.jsonl" in result.output


def test_a_start_refused_beside_a_live_call_reports_no_other_call() -> None:
    request = AsyncMock(side_effect=[VoxdRejectionError("already running"), _ENDED])
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert "Started a worker" not in result.output


def test_echo_refusal_does_not_read_a_previous_failed_call() -> None:
    request = AsyncMock(
        side_effect=VoxdRejectionError("Live calls require echo protection")
    )
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 1
    assert "Live calls require echo protection" in result.output
    request.assert_awaited_once()
    assert request.await_args is not None
    assert request.await_args.args == ("start",)


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--headset", "--aec"], "mutually exclusive"),
        (["--script", "unused.jsonl", "--headset"], "apply only to live calls"),
    ],
)
def test_conflicting_call_input_flags_are_rejected(
    flags: list[str], message: str
) -> None:
    result = runner.invoke(CallCli().build_app(), flags)
    assert result.exit_code == 2
    assert message in result.output


@pytest.mark.usefixtures("no_poll_delay")
def test_following_stops_when_voxd_reports_another_call() -> None:
    first = {**_LIVE, "trace": "/scratch/first.jsonl"}
    voxd = _Voxd(
        first, {**_LIVE, "call_id": "second", "trace": "/scratch/second.jsonl"}
    )
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 0, result.output
    assert [op for op, _ in voxd.sent] == ["start", "status"]
    assert "trace: /scratch/first.jsonl" in result.output
    assert "second" not in result.output


def test_a_second_ctrl_c_while_hanging_up_a_starting_call_exits_130() -> None:
    request = AsyncMock(side_effect=[KeyboardInterrupt, KeyboardInterrupt])
    with patch.object(DaemonControl, "request", request):
        result = runner.invoke(CallCli().build_app(), [])
    assert result.exit_code == 130
    assert "the call may still be live" in result.output


def test_max_duration_is_sent_to_voxd_with_the_start() -> None:
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--max-duration", "90"])
    assert result.exit_code == 0, result.output
    assert voxd.sent[0][1]["max_duration"] == 90.0


def test_a_call_without_max_duration_sends_no_limit() -> None:
    voxd = _Voxd(_ENDED)
    with _voxd(voxd):
        runner.invoke(CallCli().build_app(), [])
    assert "max_duration" not in voxd.sent[0][1]


@pytest.mark.parametrize("seconds", ["0", "-3"])
def test_a_max_duration_of_no_time_is_rejected(seconds: str) -> None:
    result = runner.invoke(CallCli().build_app(), ["--max-duration", seconds])
    assert result.exit_code == 2
    assert "must be above 0 seconds" in result.output


def test_max_duration_before_a_subcommand_is_rejected() -> None:
    result = runner.invoke(CallCli().build_app(), ["--max-duration", "5", "status"])
    assert result.exit_code == 2
    assert "applies only to bare `vox call`" in result.output


@pytest.mark.asyncio
async def test_daemon_control_checks_the_reply_family() -> None:
    transport = AsyncMock()

    async def reply(request: dict[str, object], **_: object) -> dict[str, object]:
        assert request["type"] == "call_status"
        return {"type": "worker_result", "id": request["id"], "result": {}}

    transport.send_and_recv.side_effect = reply
    with (
        patch("punt_vox.client.daemon_control.VoxdTransport", return_value=transport),
        pytest.raises(VoxdProtocolError, match="Unexpected call reply"),
    ):
        await DaemonControl("call").request("status", timeout=1)
    transport.close.assert_awaited_once()


@pytest.mark.parametrize("text", ["short call status", "word " * 20])
def test_a_terminal_status_line_fits_the_terminal_width(
    capsys: pytest.CaptureFixture[str],
    text: str,
) -> None:
    """A wrapped line would strand rows the next in-place rewrite cannot reach."""
    with (
        patch(
            "punt_vox.cli.commands.voice_call_follow.sys.stdout.isatty",
            return_value=True,
        ),
        patch(
            f"{_FOLLOW}.shutil.get_terminal_size",
            return_value=os.terminal_size((40, 24)),
        ),
    ):
        CallFollower._show(text)

    written = capsys.readouterr().out
    assert written.startswith("\r\x1b[K")
    expected = text if len(text) <= 39 else text[:36] + "..."
    assert written.removeprefix("\r\x1b[K") == expected


def test_terminal_call_report_starts_on_a_new_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with patch(f"{_FOLLOW}.sys.stdout.isatty", return_value=True):
        CallFollower.finish(CallStatusView(_ENDED))

    assert capsys.readouterr().out.startswith("\n")


def test_call_teardown_wait_covers_two_registrations_of_the_whole_catalog() -> None:
    """The current and one replaced registration are each deleted serially."""
    resources = 1 + len(BossTools.CATALOG)
    worst_case_s = 2 * resources * 2 * REQUEST_TIMEOUT_S
    with patch.object(DaemonControl, "request", return_value={"state": "idle"}) as rpc:
        result = runner.invoke(CallCli().build_app(), ["teardown"])
    assert result.exit_code == 0, result.output
    assert rpc.await_args is not None
    assert rpc.await_args.kwargs["timeout"] >= worst_case_s + 60.0


@pytest.mark.usefixtures("no_poll_delay")
@pytest.mark.parametrize(
    ("mode", "line"),
    [
        ("session", "context: this session"),
        (
            "fresh:no-context",
            "context: none (voxd holds no hook context for this session)",
        ),
        ("fresh:no-goal", "context: none (the session has nothing to continue yet)"),
    ],
)
def test_a_session_call_says_what_context_voxd_gave_it(
    monkeypatch: pytest.MonkeyPatch, mode: str, line: str
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1234")
    voxd = _Voxd({**_ENDED, "context": mode})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--headset"])
    assert result.exit_code == 0, result.output
    assert line in result.output.splitlines()


@pytest.mark.usefixtures("no_poll_delay")
def test_a_plain_terminal_call_prints_no_context_line() -> None:
    voxd = _Voxd({**_ENDED, "context": "fresh:no-session-id"})
    with _voxd(voxd):
        result = runner.invoke(CallCli().build_app(), ["--headset"])
    assert result.exit_code == 0, result.output
    assert "context:" not in result.output

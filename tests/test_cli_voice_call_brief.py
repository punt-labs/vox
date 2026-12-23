"""``vox call --brief``: the session's brief reaches voxd as content, never a path."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner, Result

from punt_vox.cli.call import CallCli
from punt_vox.client.daemon_control import DaemonControl
from punt_vox.core.client_errors import VoxdRejectionError

runner = CliRunner(env={"COLUMNS": "200"})

_BRIEF: dict[str, object] = {
    "topic": "which database the importer should use",
    "background": "We are building an importer.",
    "questions": [
        {
            "id": "db",
            "ask": "Which database?",
            "options": [{"id": "A", "text": "Postgres"}, {"id": "B", "text": "SQLite"}],
        },
        {"id": "retry", "ask": "How many retries?"},
    ],
}
_ENDED: dict[str, object] = {
    "state": "ended",
    "call_id": "first",
    "ended_by": "agent",
    "transcript": [],
    "tool_calls": [],
    "trace": "/scratch/call.jsonl",
}
_HANDOFF: dict[str, object] = {"call_id": "first", "status": "complete"}
_BRIEFED_END: dict[str, object] = {**_ENDED, "handoff": _HANDOFF}
_LIVE_BRIEFED: dict[str, object] = {
    "state": "live",
    "call_id": "first",
    "transcript": [],
    "tool_calls": [],
    "trace": "/scratch/call.jsonl",
    "handoff": {"call_id": "first", "status": "collecting"},
}
_BRIEF_IGNORED = "voxd did not accept the brief; restart voxd"


class _Voxd:
    def __init__(self, *statuses: object) -> None:
        self.statuses = list(statuses)
        self.sent: list[tuple[str, dict[str, object]]] = []

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        self.sent.append((operation, fields))
        reply = self.statuses[0]
        if len(self.statuses) > 1:
            self.statuses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _brief_file(tmp_path: Path, brief: object = _BRIEF) -> Path:
    path = tmp_path / "brief.json"
    path.write_text(json.dumps(brief), encoding="utf-8")
    return path


def _call(voxd: _Voxd, *args: str, stdin: str | None = None) -> Result:
    with (
        patch.object(DaemonControl, "request", side_effect=voxd.request),
        patch("punt_vox.cli.commands.voice_call_follow.asyncio.sleep", AsyncMock()),
    ):
        return runner.invoke(CallCli().build_app(), list(args), input=stdin)


def test_a_brief_file_is_sent_as_content_in_call_start(tmp_path: Path) -> None:
    voxd = _Voxd(_BRIEFED_END)
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    assert result.exit_code == 0, result.output
    operation, fields = voxd.sent[0]
    assert operation == "start_scoped"
    assert fields["brief"] == _BRIEF
    assert fields["echo_control"] == "headset"
    assert str(tmp_path) not in json.dumps(fields["brief"])


def test_a_brief_on_standard_input_is_read_for_a_dash() -> None:
    voxd = _Voxd(_BRIEFED_END)
    result = _call(voxd, "--headset", "--brief", "-", stdin=json.dumps(_BRIEF))
    assert result.exit_code == 0, result.output
    assert voxd.sent[0][1]["brief"] == _BRIEF


def test_the_call_id_is_printed_first_and_matches_the_one_sent(tmp_path: Path) -> None:
    voxd = _Voxd(_BRIEFED_END)
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    first = result.output.splitlines()[0]
    assert first == f"call: {voxd.sent[0][1]['call_id']}"


def test_an_unbriefed_call_also_prints_its_id_first() -> None:
    voxd = _Voxd(_ENDED)
    result = _call(voxd, "--headset")
    assert result.output.splitlines()[0] == f"call: {voxd.sent[0][1]['call_id']}"
    assert "brief:" not in result.output


def test_a_briefed_call_says_what_it_sent_to_the_call_agent(tmp_path: Path) -> None:
    voxd = _Voxd(_BRIEFED_END)
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    size = len(json.dumps(_BRIEF, separators=(",", ":")).encode())
    assert result.output.splitlines()[1] == (
        f"brief: {size:,} bytes, 2 questions sent to the call agent"
    )


def test_no_brief_places_a_call_without_one() -> None:
    voxd = _Voxd(_ENDED)
    result = _call(voxd, "--headset", "--no-brief")
    assert result.exit_code == 0, result.output
    assert "brief" not in voxd.sent[0][1]


def test_no_brief_and_brief_together_are_a_usage_error(tmp_path: Path) -> None:
    voxd = _Voxd(_ENDED)
    result = _call(
        voxd, "--headset", "--no-brief", "--brief", str(_brief_file(tmp_path))
    )
    assert result.exit_code == 2, result.output
    assert voxd.sent == []


@pytest.mark.parametrize(
    ("text", "message"),
    [("{nope", "not valid JSON"), ('["a"]', "must be a JSON object"), ("", "empty")],
)
def test_a_malformed_brief_is_a_usage_error_before_voxd_is_called(
    tmp_path: Path, text: str, message: str
) -> None:
    path = tmp_path / "brief.json"
    path.write_text(text, encoding="utf-8")
    voxd = _Voxd(_ENDED)
    result = _call(voxd, "--headset", "--brief", str(path))
    assert result.exit_code == 2, result.output
    assert message in result.output
    assert voxd.sent == []


def test_a_missing_brief_file_is_a_usage_error(tmp_path: Path) -> None:
    voxd = _Voxd(_ENDED)
    result = _call(voxd, "--headset", "--brief", str(tmp_path / "gone.json"))
    assert result.exit_code == 2, result.output
    assert voxd.sent == []


def test_a_daemon_refusal_of_the_brief_prints_plainly_and_exits_one(
    tmp_path: Path,
) -> None:
    refusal = VoxdRejectionError('brief: question "db" has no ask')
    voxd = _Voxd(refusal)
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    assert result.exit_code == 1
    assert 'brief: question "db" has no ask' in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("flag", ["--brief", "--no-brief"])
def test_brief_flags_before_a_subcommand_are_usage_errors(
    tmp_path: Path, flag: str
) -> None:
    args = [flag, str(_brief_file(tmp_path))] if flag == "--brief" else [flag]
    result = _call(_Voxd(_ENDED), *args, "status")
    assert result.exit_code == 2, result.output


def test_a_voxd_that_ignores_the_brief_fails_the_call_and_hangs_it_up(
    tmp_path: Path,
) -> None:
    voxd = _Voxd(_ENDED)  # An old daemon: no handoff on a call it was briefed for.
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    assert result.exit_code == 1, result.output
    assert _BRIEF_IGNORED in result.output
    assert [op for op, _ in voxd.sent] == ["start_scoped", "stop_scoped"]


def test_the_brief_notice_is_not_printed_when_voxd_never_took_the_brief(
    tmp_path: Path,
) -> None:
    result = _call(_Voxd(_ENDED), "--headset", "--brief", str(_brief_file(tmp_path)))
    assert "bytes" not in result.output


def test_the_brief_notice_is_not_printed_when_voxd_refuses_the_start(
    tmp_path: Path,
) -> None:
    voxd = _Voxd(VoxdRejectionError("brief: too long"))
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    assert "bytes" not in result.output


def test_a_final_status_without_a_handoff_on_a_briefed_call_fails(
    tmp_path: Path,
) -> None:
    voxd = _Voxd(_LIVE_BRIEFED, _ENDED)
    result = _call(voxd, "--headset", "--brief", str(_brief_file(tmp_path)))
    assert result.exit_code == 1, result.output
    assert _BRIEF_IGNORED in result.output


def test_an_unbriefed_call_needs_no_handoff() -> None:
    result = _call(_Voxd(_ENDED), "--headset", "--no-brief")
    assert result.exit_code == 0, result.output
    assert _BRIEF_IGNORED not in result.output


def _shared_dir(tmp_path: Path, dir_mode: int, file_mode: int) -> Path:
    path = _brief_file(tmp_path)
    path.chmod(file_mode)
    tmp_path.chmod(dir_mode)
    return path


def test_a_brief_others_can_read_in_a_directory_others_can_enter_is_refused(
    tmp_path: Path,
) -> None:
    path = _shared_dir(tmp_path, 0o755, 0o644)
    try:
        voxd = _Voxd(_BRIEFED_END)
        result = _call(voxd, "--headset", "--brief", str(path))
    finally:
        tmp_path.chmod(0o700)
    assert result.exit_code == 2, result.output
    assert "can be read by other users" in result.output
    assert "chmod 700" in result.output
    assert voxd.sent == []


def test_a_private_brief_in_a_shared_directory_is_accepted(tmp_path: Path) -> None:
    path = _shared_dir(tmp_path, 0o755, 0o600)
    try:
        result = _call(_Voxd(_BRIEFED_END), "--headset", "--brief", str(path))
    finally:
        tmp_path.chmod(0o700)
    assert result.exit_code == 0, result.output


def test_a_brief_in_a_private_directory_is_accepted_whatever_the_file_mode(
    tmp_path: Path,
) -> None:
    path = _shared_dir(tmp_path, 0o700, 0o644)
    result = _call(_Voxd(_BRIEFED_END), "--headset", "--brief", str(path))
    assert result.exit_code == 0, result.output


def test_a_brief_on_standard_input_has_no_file_to_check() -> None:
    result = _call(
        _Voxd(_BRIEFED_END), "--headset", "--brief", "-", stdin=json.dumps(_BRIEF)
    )
    assert result.exit_code == 0, result.output

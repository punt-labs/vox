"""Tests for ``vox call context``: the command holds the query it runs."""

from __future__ import annotations

import json

import pytest
import typer
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.cli.call_context import CallContextCommand
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.plugins.claude_code.hook_context_client import HookContextClient


def test_show_runs_the_held_query_for_the_named_session(
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked: list[str] = []

    async def query(session: str) -> dict[str, object]:
        asked.append(session)
        return {"goal": "inspect"}

    CallContextCommand(query).show("session-a")

    assert asked == ["session-a"]
    assert json.loads(capsys.readouterr().out) == {"goal": "inspect"}


def test_show_exits_one_when_the_daemon_is_unreachable(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def query(session: str) -> dict[str, object]:
        raise VoxdConnectionError(session)

    with pytest.raises(typer.Exit) as exc:
        CallContextCommand(query).show("session-a")

    assert exc.value.exit_code == 1
    assert "Hook context unavailable" in capsys.readouterr().err


def test_vox_call_context_looks_up_the_snapshot_query_when_it_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A patch applied after the root app is built still reaches the command."""
    asked: list[str] = []

    async def fake_snapshot(session: str) -> dict[str, object]:
        asked.append(session)
        return {"goal": "patched"}

    monkeypatch.setattr(HookContextClient, "snapshot", fake_snapshot)

    result = CliRunner().invoke(app, ["call", "context", "--session", "x"])

    assert (result.exit_code, asked, result.stdout) == (
        0,
        ["x"],
        json.dumps({"goal": "patched"}, indent=2) + "\n",
    )

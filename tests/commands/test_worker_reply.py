"""Tests for ``WorkerReply`` -- one worker request and its printed answer."""

from __future__ import annotations

from typing import Self, final

import pytest
import typer

from punt_vox.cli.commands.worker_reply import WorkerReply
from punt_vox.cli.commands.worker_requests import WorkerRequests
from punt_vox.core.client_errors import VoxdProtocolError


@final
class _Rpc:
    """Answer every request with one reply, or refuse with one message."""

    __slots__ = ("_reply",)
    _reply: object

    def __new__(cls, reply: object) -> Self:
        self = super().__new__(cls)
        self._reply = reply
        return self

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply


def _reply(answer: object) -> WorkerReply:
    return WorkerReply(WorkerRequests(_Rpc(answer)))


def test_show_prints_the_result_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    _reply([{"id": "w"}]).show("list")
    assert '"id": "w"' in capsys.readouterr().out


def test_a_refusal_exits_one_with_the_reason(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(typer.Exit) as exited:
        _reply(VoxdProtocolError("no such worker w")).show("stop", worker_id="w")
    assert exited.value.exit_code == 1
    assert "Worker unavailable: no such worker w" in capsys.readouterr().err


def test_paths_print_one_per_line(capsys: pytest.CaptureFixture[str]) -> None:
    _reply(["/a", "/b"]).show_paths("repos", as_json=False)
    assert capsys.readouterr().out == "/a\n/b\n"


def test_paths_print_a_json_array(capsys: pytest.CaptureFixture[str]) -> None:
    _reply(["/a"]).show_paths("repos", as_json=True)
    assert capsys.readouterr().out == '["/a"]\n'


def test_a_reply_that_is_not_a_list_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(typer.Exit) as exited:
        _reply({"not": "a list"}).show_paths("repos", as_json=False)
    assert exited.value.exit_code == 1
    assert "vox: worker repos: expected a list of paths" in capsys.readouterr().err

"""Tests for punt_vox.client.settings_exchange -- one setting sent, answered in-band."""

from __future__ import annotations

from pathlib import Path
from typing import final

import pytest

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest

_ROOT = Path("/work/repo")


@final
class _Sender:
    """A client that answers each request with a fixed reply, or raises it."""

    def __init__(self, reply: SettingsReply | Exception) -> None:
        self._reply = reply
        self.requests: list[SettingsRequest] = []

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        self.requests.append(request)
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply


def _exchange(sender: _Sender, written: list[str]) -> SettingsExchange:
    delivery = SettingsDelivery(
        lambda: sender, lambda: written.append("x"), patient=False
    )
    return SettingsExchange(lambda: _ROOT, delivery)


class TestSend:
    @pytest.mark.parametrize(
        ("setting", "value", "request_"),
        [
            ("notify", "c", SettingsRequest(repo=str(_ROOT), notify="c")),
            ("speak", "n", SettingsRequest(repo=str(_ROOT), speak="n")),
        ],
    )
    def test_the_request_names_the_setting_and_the_repo(
        self, setting: str, value: str, request_: SettingsRequest
    ) -> None:
        sender = _Sender(SettingsReply(notify="c"))
        _exchange(sender, []).send(setting, value)
        assert sender.requests == [request_]

    def test_a_landed_write_returns_the_reply_and_runs_the_callback(self) -> None:
        written: list[str] = []
        reply = _exchange(_Sender(SettingsReply(speak="y")), written).send("speak", "y")
        assert reply == SettingsReply(speak="y")
        assert written == ["x"]

    def test_a_refusal_is_returned_and_runs_no_callback(self) -> None:
        written: list[str] = []
        refused = SettingsReply(error="vox.md: no closing ---")
        reply = _exchange(_Sender(refused), written).send("notify", "y")
        assert reply == refused
        assert written == []

    @pytest.mark.parametrize(
        "fault",
        [VoxdConnectionError("voxd is not running"), VoxdProtocolError("bad reply")],
    )
    def test_a_daemon_fault_is_an_error_reply(self, fault: Exception) -> None:
        written: list[str] = []
        reply = _exchange(_Sender(fault), written).send("speak", "y")
        assert reply == SettingsReply(error=str(fault))
        assert written == []

    @pytest.mark.parametrize(("setting", "value"), [("notify", "loud"), ("speak", "x")])
    def test_a_value_the_setting_cannot_hold_is_an_error_reply(
        self, setting: str, value: str
    ) -> None:
        sender = _Sender(SettingsReply())
        reply = _exchange(sender, []).send(setting, value)
        assert reply.error is not None
        assert sender.requests == []


class TestRoots:
    def test_a_process_uses_the_directory_it_works_in(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Not the repo root: settings nearer the process are read first."""
        (tmp_path / ".git").mkdir()
        (tmp_path / "pkg").mkdir()
        monkeypatch.chdir(tmp_path / "pkg")
        sender = _Sender(SettingsReply(speak="y"))
        SettingsExchange.over(lambda: sender, lambda: None).send("speak", "y")
        here = SettingsRequest(repo=str(Path.cwd()), speak="y")
        assert sender.requests == [here]

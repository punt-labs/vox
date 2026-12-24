"""The daemon's one writer of a repo's notify and speak settings."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.config import ConfigStore
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.types.session_settings import (
    InvalidSettingsRequestError,
    SettingsReply,
    SettingsRequest,
)
from punt_vox.daemon.session_settings.handler import SessionSettingsHandler
from punt_vox.daemon.session_settings.settings import SessionSettings

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

_REPO = "/work/repo"


def _apply(**fields: str) -> SettingsReply:
    return SessionSettings().apply(SettingsRequest(repo=_REPO, **fields))


class TestRequest:
    def test_names_exactly_one_setting(self) -> None:
        with pytest.raises(InvalidSettingsRequestError, match="exactly one"):
            SettingsRequest(repo=_REPO, notify="y", speak="y")
        with pytest.raises(InvalidSettingsRequestError, match="exactly one"):
            SettingsRequest(repo=_REPO)

    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ({"notify": "x"}, "notify"),
            ({"notify": "loud"}, "notify"),
            ({"speak": "c"}, "speak"),
        ],
    )
    def test_refuses_a_value_the_setting_cannot_hold(
        self, fields: dict[str, str], message: str
    ) -> None:
        with pytest.raises(InvalidSettingsRequestError, match=message):
            SettingsRequest(repo=_REPO, **fields)

    def test_refuses_a_repo_that_is_not_an_absolute_path(self) -> None:
        with pytest.raises(InvalidSettingsRequestError, match="absolute"):
            SettingsRequest(repo="repo", notify="y")

    def test_wire_round_trip(self) -> None:
        request = SettingsRequest(repo=_REPO, notify="c")
        assert request.to_wire() == {
            "type": "session_settings",
            "repo": _REPO,
            "notify": "c",
        }


class TestApply:
    def test_notify_persists_the_level(self, hermetic_config: Path) -> None:
        reply = _apply(notify="c")
        assert reply.error is None
        assert reply.notify == "c"
        assert ConfigStore(hermetic_config).read_field("notify") == "c"

    def test_speak_persists_the_mode(self, hermetic_config: Path) -> None:
        reply = _apply(speak="y")
        assert (reply.notify, reply.speak) == (None, "y")
        assert ConfigStore(hermetic_config).read_field("speak") == "y"

    def test_enabling_notify_turns_speech_on_while_speak_is_unset(
        self, hermetic_config: Path
    ) -> None:
        reply = _apply(notify="y")
        assert reply.speak == "y"
        assert ConfigStore(hermetic_config).read_field("speak") == "y"

    def test_enabling_notify_keeps_a_speak_choice_the_user_made(
        self, hermetic_config: Path
    ) -> None:
        _apply(speak="n")
        reply = _apply(notify="c")
        assert reply.speak is None
        assert ConfigStore(hermetic_config).read_field("speak") == "n"

    def test_an_unreadable_settings_file_is_refused_and_nothing_is_written(
        self, hermetic_config: Path
    ) -> None:
        tracked = hermetic_config / "vox.md"
        tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")
        reply = _apply(notify="c")
        assert reply.error == f"{tracked}: no closing ---"
        assert not (hermetic_config / "vox.local.md").exists()

    def test_a_notice_the_write_raised_rides_the_reply(
        self, hermetic_config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def noticing(_start: Path | None = None) -> Path:
            SeedNotices.report("vox.local.md left trackable: git said why")
            return hermetic_config

        monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", noticing)
        reply = _apply(notify="y")
        assert reply.error is None
        assert reply.warning == "vox.local.md left trackable: git said why"

    def test_a_filesystem_fault_is_an_error_reply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def held(_start: Path | None = None) -> Path:
            raise TimeoutError("another vox/punt process is writing; retry")

        monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", held)
        reply = _apply(speak="y")
        assert reply.error == "another vox/punt process is writing; retry"


class TestConcurrentChanges:
    def test_a_mute_landing_mid_notify_is_not_overwritten(
        self, hermetic_config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """notify reads "speak unset", a mute lands, notify must not write speak y."""
        computed, release = threading.Event(), threading.Event()
        real = SessionSettings._changes  # pyright: ignore[reportPrivateUsage]

        def slow(request: SettingsRequest, store: ConfigStore) -> dict[str, str]:
            changes = real(request, store)
            if request.notify is not None:
                computed.set()
                release.wait(timeout=2)
            return changes

        monkeypatch.setattr(SessionSettings, "_changes", staticmethod(slow))
        first = threading.Thread(target=_apply, kwargs={"notify": "y"})
        first.start()
        assert computed.wait(timeout=2)
        second = threading.Thread(target=_apply, kwargs={"speak": "n"})
        second.start()
        second.join(timeout=0.3)
        release.set()
        first.join(timeout=5)
        second.join(timeout=5)

        assert ConfigStore(hermetic_config).read_field("speak") == "n"


class TestHandler:
    def test_answers_with_the_settings_it_wrote(
        self,
        recording_socket: tuple[WebSocket, list[dict[str, object]]],
        hermetic_config: Path,
    ) -> None:
        websocket, sent = recording_socket
        msg: dict[str, object] = {
            "type": "session_settings",
            "id": "r1",
            "repo": _REPO,
            "notify": "c",
        }
        asyncio.run(SessionSettingsHandler(SessionSettings())(msg, websocket))
        assert sent == [
            {"type": "session_settings", "id": "r1", "notify": "c", "speak": "y"}
        ]
        assert ConfigStore(hermetic_config).read_field("notify") == "c"

    def test_rejects_a_request_naming_two_settings(
        self, recording_socket: tuple[WebSocket, list[dict[str, object]]]
    ) -> None:
        websocket, sent = recording_socket
        msg: dict[str, object] = {
            "type": "session_settings",
            "id": "r2",
            "repo": _REPO,
            "notify": "y",
            "speak": "y",
        }
        asyncio.run(SessionSettingsHandler(SessionSettings())(msg, websocket))
        assert sent[0]["type"] == "error"
        assert "exactly one" in str(sent[0]["message"])

    def test_rejects_a_field_that_is_not_a_string(
        self, recording_socket: tuple[WebSocket, list[dict[str, object]]]
    ) -> None:
        websocket, sent = recording_socket
        msg: dict[str, object] = {
            "type": "session_settings",
            "id": "r3",
            "repo": _REPO,
            "notify": 1,
        }
        asyncio.run(SessionSettingsHandler(SessionSettings())(msg, websocket))
        assert sent[0]["type"] == "error"

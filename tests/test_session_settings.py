"""The daemon's one writer of a repo's notify, speak and vibe settings."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.config import ConfigStore
from punt_vox.core.paths import user_state_dir
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.session_settings import (
    InvalidSettingsRequestError,
    SettingsReply,
    SettingsRequest,
)
from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest
from punt_vox.core.vibe import VibeChange
from punt_vox.core.vibe_cadence import DEFAULT_THRESHOLD, VibeCadence
from punt_vox.daemon.session_settings.handler import SessionSettingsHandler
from punt_vox.daemon.session_settings.nudge_handler import VibeNudgeHandler
from punt_vox.daemon.session_settings.session_record import SessionRecord
from punt_vox.daemon.session_settings.sessions import SessionStore
from punt_vox.daemon.session_settings.settings import SessionSettings

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

_REPO = "/work/repo"


def _request(notify: str | None = None, speak: str | None = None) -> SettingsRequest:
    return SettingsRequest(repo=_REPO, notify=notify, speak=speak)


def _apply(notify: str | None = None, speak: str | None = None) -> SettingsReply:
    return SessionSettings().apply(_request(notify, speak))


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
            _request(**fields)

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

    def test_notify_leaves_an_unset_speak_mode_unset(
        self, hermetic_config: Path
    ) -> None:
        reply = _apply(notify="y")
        assert reply.speak is None
        assert ConfigStore(hermetic_config).read_field("speak") is None

    def test_notify_keeps_a_speak_choice_the_user_made(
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


class TestApplyVibe:
    """The daemon applies the vibe rules, whichever client asked."""

    @staticmethod
    def _change(change: VibeChange) -> SettingsReply:
        return SessionSettings().apply(SettingsRequest(repo=_REPO, vibe=change))

    @pytest.mark.parametrize("mode", ["auto", "off"])
    def test_auto_and_off_clear_the_cluster(
        self, hermetic_config: Path, mode: str
    ) -> None:
        store = ConfigStore(hermetic_config)
        self._change(VibeChange(mood="sad", tags="[low]", mode="manual"))
        reply = self._change(VibeChange(mode=mode))
        config = store.read()
        assert reply.written()["vibe_mode"] == mode
        assert (config.vibe_mode, config.vibe, config.vibe_tags) == (mode, None, None)

    def test_a_mood_alone_resets_the_tags_and_keeps_the_mode(
        self, hermetic_config: Path
    ) -> None:
        store = ConfigStore(hermetic_config)
        store.write_fields({"vibe_tags": "[low]"})
        self._change(VibeChange(mood="calm"))
        config = store.read()
        assert (config.vibe, config.vibe_tags) == ("calm", None)
        assert config.vibe_mode == "auto"

    def test_a_refused_change_writes_nothing(self, hermetic_config: Path) -> None:
        reply = self._change(VibeChange(mood="two\nlines"))
        assert reply.error is not None
        assert reply.written() == {}
        assert ConfigStore(hermetic_config).read_field("vibe") is None

    @pytest.mark.parametrize("change", [VibeChange(), VibeChange(mode="sideways")])
    def test_a_change_that_means_nothing_is_no_request(
        self, change: VibeChange
    ) -> None:
        with pytest.raises(InvalidSettingsRequestError):
            SettingsRequest(repo=_REPO, vibe=change)


class TestNudge:
    """voxd counts prompts toward the vibe reminder, one at a time."""

    @staticmethod
    def _repo(tmp_path: Path, **fields: str) -> tuple[Path, ConfigStore]:
        """Return a repo with its own settings, and the store that reads them."""
        (tmp_path / ".git").mkdir()
        store = ConfigStore(tmp_path / ".punt-labs" / "vox")
        store.write_fields({"vibe_mode": "auto", "notify": "y", **fields})
        return tmp_path, store

    @staticmethod
    def _stand_at(turns: int) -> None:
        """Leave the session's stored count at *turns*."""
        SessionStore.installed().put("s", SessionRecord(turns=turns))

    @staticmethod
    def _turns(session: str = "s") -> int:
        """Return the count stored for *session*."""
        return SessionStore.installed().get(session).turns

    def test_prompts_climb_to_the_reminder_and_start_over(self, tmp_path: Path) -> None:
        root, _ = self._repo(tmp_path)
        request = NudgeRequest(repo=str(root), session="s")
        settings = SessionSettings()
        replies = [settings.nudge(request) for _ in range(DEFAULT_THRESHOLD)]
        assert [r.due for r in replies] == [False] * (DEFAULT_THRESHOLD - 1) + [True]
        assert [r.turns for r in replies] == [*range(1, DEFAULT_THRESHOLD), 0]
        assert self._turns() == 0

    def test_prompts_arriving_together_are_each_counted(self, tmp_path: Path) -> None:
        root, _ = self._repo(tmp_path)
        request = NudgeRequest(repo=str(root), session="s")
        settings = SessionSettings(VibeCadence(threshold=1000))
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(settings.nudge, [request] * 40))
        assert self._turns() == 40

    @pytest.mark.parametrize("mode", ["manual", "off"])
    def test_outside_auto_nothing_is_written(self, tmp_path: Path, mode: str) -> None:
        root, _ = self._repo(tmp_path, vibe_mode=mode)
        self._stand_at(4)
        reply = SessionSettings().nudge(NudgeRequest(repo=str(root), session="s"))
        assert reply == NudgeReply(mode=mode, before=4, turns=4)
        assert self._turns() == 4

    @pytest.mark.parametrize("mode", ["auto", "manual"])
    def test_reset_starts_over_in_any_mode(self, tmp_path: Path, mode: str) -> None:
        root, _ = self._repo(tmp_path, vibe_mode=mode)
        self._stand_at(3)
        reply = SessionSettings().nudge(
            NudgeRequest(repo=str(root), session="s", reset=True)
        )
        assert reply == NudgeReply(mode=mode, before=3, turns=0)
        assert self._turns() == 0

    def test_a_count_writes_nothing_in_the_repo(self, tmp_path: Path) -> None:
        root, _ = self._repo(tmp_path)
        before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        assert SessionSettings().nudge(NudgeRequest(repo=str(root), session="s")).turns
        assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before

    def test_each_session_has_its_own_count(self, tmp_path: Path) -> None:
        root, _ = self._repo(tmp_path)
        settings = SessionSettings()
        for _ in range(3):
            settings.nudge(NudgeRequest(repo=str(root), session="s"))
        settings.nudge(NudgeRequest(repo=str(root), session="t"))
        settings.nudge(NudgeRequest(repo=str(root), session="t", reset=True))
        assert (self._turns("s"), self._turns("t")) == (3, 0)

    def test_an_unreadable_session_file_is_an_error_and_is_kept(
        self, tmp_path: Path
    ) -> None:
        """Replacing it would drop what every other session holds."""
        root, _ = self._repo(tmp_path)
        path = user_state_dir() / "sessions.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{", encoding="utf-8")
        reply = SessionSettings().nudge(NudgeRequest(repo=str(root), session="s"))
        assert "sessions.json" in str(reply.error)
        assert (reply.turns, reply.due) == (0, False)
        assert path.read_text(encoding="utf-8") == "{"

    def test_a_due_reminder_waits_for_a_count_that_can_be_saved(
        self, tmp_path: Path
    ) -> None:
        """Without this, every prompt after the threshold would be due one."""
        root, _ = self._repo(tmp_path)
        self._stand_at(DEFAULT_THRESHOLD - 1)
        with patch.object(AtomicFile, "replace", side_effect=OSError("full")):
            reply = SessionSettings().nudge(NudgeRequest(repo=str(root), session="s"))
        assert (reply.due, reply.turns, reply.error) == (
            False,
            DEFAULT_THRESHOLD - 1,
            "full",
        )
        assert self._turns() == DEFAULT_THRESHOLD - 1

    def test_an_unreadable_settings_file_is_left_as_it_was(
        self, tmp_path: Path
    ) -> None:
        root, _ = self._repo(tmp_path)
        path = root / ".punt-labs" / "vox" / "vox.local.md"
        original = b'---\nvibe_mode: "off"\n---\n\xff\n'
        path.write_bytes(original)
        reply = SessionSettings().nudge(NudgeRequest(repo=str(root), session="s"))
        assert reply.error is not None
        assert path.read_bytes() == original

    def test_a_file_with_no_closing_fence_is_left_as_it_was(
        self, tmp_path: Path
    ) -> None:
        """A lenient read sees no fields, so a write would replace the file."""
        root, _ = self._repo(tmp_path)
        config = root / ".punt-labs" / "vox"
        (config / "vox.md").write_text('---\nvibe_mode: "auto"\n---\n')
        original = '---\nvibe_mode: "auto"\nvoice: "roger"\n'
        (config / "vox.local.md").write_text(original)
        settings = SessionSettings()
        for reset in (False, True):
            reply = settings.nudge(
                NudgeRequest(repo=str(root), session="s", reset=reset)
            )
            assert "no closing ---" in str(reply.error)
            assert (config / "vox.local.md").read_text() == original

    @pytest.mark.parametrize("field", ["notify", "speak"])
    def test_a_muted_session_counts_nothing(self, tmp_path: Path, field: str) -> None:
        root, _ = self._repo(tmp_path, **{field: "n"})
        self._stand_at(4)
        reply = SessionSettings().nudge(NudgeRequest(repo=str(root), session="s"))
        assert reply == NudgeReply(mode="auto", before=4, turns=4)
        assert self._turns() == 4

    def test_an_enabled_repo_reading_its_workspace_settings_is_not_muted(
        self, tmp_path: Path
    ) -> None:
        """Enablement is the session's repo's, not the daemon's own directory's."""
        ConfigStore(tmp_path / ".punt-labs" / "vox").write_fields({"vibe_mode": "auto"})
        repo = tmp_path / "child"
        (repo / ".git").mkdir(parents=True)
        marker = repo / ".punt-labs" / "local" / "vox" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
        assert (
            SessionSettings().nudge(NudgeRequest(repo=str(repo), session="s")).turns
            == 1
        )
        assert self._turns() == 1

    def test_the_handler_counts_and_replies(
        self,
        recording_socket: tuple[WebSocket, list[dict[str, object]]],
        tmp_path: Path,
    ) -> None:
        websocket, sent = recording_socket
        root, _ = self._repo(tmp_path)
        msg: dict[str, object] = {
            "id": "n1",
            "repo": str(root),
            "session": "s",
            "reset": False,
        }
        asyncio.run(VibeNudgeHandler(SessionSettings())(msg, websocket))
        assert sent == [
            {
                "type": "vibe_nudge",
                "id": "n1",
                "mode": "auto",
                "before": 0,
                "turns": 1,
                "due": False,
            }
        ]

    @pytest.mark.parametrize(
        "fields",
        [
            {},
            {"repo": "work"},
            {"repo": "/work"},
            {"repo": "/w", "reset": 1},
            {"repo": "/w", "session": " "},
            {"repo": "/w", "session": None},
        ],
    )
    def test_the_handler_rejects_a_request_built_wrongly(
        self,
        recording_socket: tuple[WebSocket, list[dict[str, object]]],
        fields: dict[str, object],
    ) -> None:
        websocket, sent = recording_socket
        msg: dict[str, object] = {"id": "n2", "session": "s", "reset": False, **fields}
        if fields == {"repo": "/work"}:
            del msg["reset"]
        asyncio.run(VibeNudgeHandler(SessionSettings())(msg, websocket))
        assert [frame["type"] for frame in sent] == ["error"]


class TestHandler:
    def test_a_vibe_change_round_trips(
        self,
        recording_socket: tuple[WebSocket, list[dict[str, object]]],
        hermetic_config: Path,
    ) -> None:
        websocket, sent = recording_socket
        change = VibeChange(mood="calm", tags="[calm]")
        request = SettingsRequest(repo=_REPO, vibe=change)
        msg = {**request.to_wire(), "id": "v1"}
        asyncio.run(SessionSettingsHandler(SessionSettings())(msg, websocket))
        assert sent == [
            {
                "type": "session_settings",
                "id": "v1",
                "vibe": {"mood": "calm", "tags": "[calm]"},
            }
        ]
        reply = SettingsReply.from_wire(JsonObject.coerce(sent[0], "reply"))
        assert reply.vibe == change
        assert ConfigStore(hermetic_config).read_field("vibe_tags") == "[calm]"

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
        assert sent == [{"type": "session_settings", "id": "r1", "notify": "c"}]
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

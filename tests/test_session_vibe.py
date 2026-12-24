"""A session's own vibe over its repo's, as the daemon keeps it."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.paths import user_state_dir
from punt_vox.core.types.session_settings import (
    InvalidSettingsRequestError,
    SettingsRequest,
)
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.core.types.vibe_nudge import NudgeRequest
from punt_vox.core.vibe import VibeChange
from punt_vox.core.vibe_state import VibeState
from punt_vox.daemon.session_settings.session_record import (
    RETENTION_SECONDS,
    SessionRecord,
)
from punt_vox.daemon.session_settings.sessions import SessionStore
from punt_vox.daemon.session_settings.settings import SessionSettings
from punt_vox.daemon.session_settings.view_handler import SessionViewHandler

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

_REPO = "/work/repo"
_CALM = VibeState("manual", "calm", "[calm]")
_TO_CALM = VibeChange.from_cli("calm")
_OFF = VibeChange(mode="off")


@pytest.fixture
def settings(hermetic_config: Path) -> SessionSettings:
    """Return the daemon's settings over a repo that is on, with no vibe set."""
    (hermetic_config / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
    return SessionSettings()


def _change(
    settings: SessionSettings, change: VibeChange, session: str | None = None
) -> str | None:
    request = SettingsRequest(repo=_REPO, vibe=change, session=session)
    return settings.apply(request).error


def _view(settings: SessionSettings, session: str | None = None) -> SessionView:
    return settings.view(ViewRequest(repo=_REPO, session=session))


def test_only_a_vibe_can_be_one_sessions_own() -> None:
    with pytest.raises(InvalidSettingsRequestError, match="for a repo"):
        SettingsRequest(repo=_REPO, notify="c", session="a")


def test_one_sessions_change_does_not_stand_in_for_anothers() -> None:
    mine = SettingsRequest(repo=_REPO, vibe=_OFF, session="a")
    yours = SettingsRequest(repo=_REPO, vibe=_OFF, session="b")
    default = SettingsRequest(repo=_REPO, vibe=_OFF)
    assert mine.supersedes(mine)
    assert not mine.supersedes(yours)
    assert not mine.supersedes(default)


def test_a_sessions_vibe_is_seen_by_it_alone(settings: SessionSettings) -> None:
    assert _change(settings, _TO_CALM, "a") is None
    assert _view(settings, "a").vibe == _CALM
    assert _view(settings, "b").vibe == VibeState()
    assert _view(settings).vibe == VibeState()


def test_the_default_moves_only_sessions_that_chose_nothing(
    settings: SessionSettings,
) -> None:
    _change(settings, _TO_CALM, "a")
    _change(settings, _OFF)
    assert _view(settings, "a").vibe == _CALM
    assert _view(settings, "b").vibe == VibeState("off")


def test_a_change_starts_from_the_vibe_the_session_sees(
    settings: SessionSettings,
) -> None:
    _change(settings, _TO_CALM)
    _change(settings, VibeChange(tags="[sigh]"), "a")
    _change(settings, _OFF)
    assert _view(settings, "a").vibe == VibeState("manual", "calm", "[sigh]")


def test_only_naming_a_mode_starts_the_count_over(settings: SessionSettings) -> None:
    store = SessionStore.installed()
    store.put("a", SessionRecord(turns=2))
    _change(settings, VibeChange(tags="[sigh]"), "a")
    assert store.get("a").turns == 2
    _change(settings, VibeChange(mode="auto"), "a")
    assert store.get("a").turns == 0


def test_ending_a_session_keeps_its_vibe(settings: SessionSettings) -> None:
    _change(settings, _TO_CALM, "a")
    settings.nudge(NudgeRequest(repo=_REPO, session="a", reset=True))
    assert _view(settings, "a").vibe == _CALM


def test_a_directory_with_no_vox_settings_is_not_configured_and_not_counted(
    settings: SessionSettings, outside_repo: Path
) -> None:
    where = str(outside_repo)
    assert not settings.view(ViewRequest(repo=where)).configured
    assert settings.nudge(NudgeRequest(repo=where, session="a")).turns == 0


def test_an_unreadable_sessions_file_shows_the_default_and_is_named(
    settings: SessionSettings,
) -> None:
    _change(settings, _TO_CALM, "a")
    (user_state_dir() / "sessions.json").write_text("{", encoding="utf-8")
    view = _view(settings, "a")
    assert view.vibe == VibeState()
    assert view.unreadable is not None
    assert "sessions.json" in view.unreadable
    assert _change(settings, _OFF, "a") is not None


def test_the_handler_answers_with_the_view(
    settings: SessionSettings,
    recording_socket: tuple[WebSocket, list[dict[str, object]]],
) -> None:
    websocket, sent = recording_socket
    _change(settings, _TO_CALM, "a")
    msg: dict[str, object] = {"id": "v1", "repo": _REPO, "session": "a"}
    asyncio.run(SessionViewHandler(settings)(msg, websocket))
    assert sent == [{**_view(settings, "a").to_wire(), "id": "v1"}]


@pytest.mark.parametrize(
    "fields", [{}, {"repo": "work"}, {"repo": _REPO, "session": " "}]
)
def test_the_handler_rejects_a_request_built_wrongly(
    recording_socket: tuple[WebSocket, list[dict[str, object]]],
    fields: dict[str, object],
) -> None:
    websocket, sent = recording_socket
    asyncio.run(SessionViewHandler(SessionSettings())({"id": "v", **fields}, websocket))
    assert [frame["type"] for frame in sent] == ["error"]


def test_an_unreadable_settings_file_blocks_only_a_first_choice(
    settings: SessionSettings, hermetic_config: Path
) -> None:
    _change(settings, _TO_CALM, "a")
    (hermetic_config / "vox.local.md").write_bytes(b"\xff")
    assert _change(settings, _OFF, "a") is None
    assert _change(settings, _OFF, "b") is not None


def test_a_session_in_use_is_not_forgotten(tmp_path: Path) -> None:
    now = 0.0
    store = SessionStore(tmp_path / "s.json", lambda: now)
    store.put("a", SessionRecord(vibe=_CALM))
    now = RETENTION_SECONDS - 1
    store.count("a", store.get("a"), 0)
    now = RETENTION_SECONDS + 1
    store.put("b", SessionRecord(turns=1))
    assert store.get("a").vibe == _CALM


def test_a_session_used_today_is_not_written_again(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "s.json", lambda: 60.0)
    store.put("a", SessionRecord(turns=1))
    (tmp_path / "s.json").chmod(0o400)
    before = (tmp_path / "s.json").stat().st_mtime_ns
    store.count("a", store.get("a"), 1)
    assert (tmp_path / "s.json").stat().st_mtime_ns == before

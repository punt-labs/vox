"""Tests for punt_vox.daemon.session_settings.sessions -- what each session holds."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.types.session_view import SessionView
from punt_vox.core.vibe_state import VibeState
from punt_vox.daemon.session_settings.session_record import (
    RETENTION_SECONDS,
    SessionRecord,
)
from punt_vox.daemon.session_settings.sessions import SessionStore

if TYPE_CHECKING:
    from pathlib import Path


def test_a_session_never_seen_holds_nothing(tmp_path: Path) -> None:
    assert SessionStore(tmp_path / "s.json").get("a") == SessionRecord()


def test_a_record_survives_a_new_store_over_the_same_file(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    SessionStore(path, lambda: 7.9).put("a", SessionRecord(turns=3))
    assert SessionStore(path, lambda: 8.0).get("a") == SessionRecord(turns=3, used=7)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_one_session_is_stored_beside_another(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "s.json")
    store.put("a", SessionRecord(turns=3))
    store.put("b", SessionRecord(turns=1))
    assert (store.get("a").turns, store.get("b").turns) == (3, 1)


def test_a_session_long_unused_is_forgotten_by_the_next_write(tmp_path: Path) -> None:
    now = 0.0
    store = SessionStore(tmp_path / "s.json", lambda: now)
    store.put("old", SessionRecord(turns=3))
    now = RETENTION_SECONDS - 1
    store.put("new", SessionRecord(turns=1))
    assert store.get("old").turns == 3
    now = RETENTION_SECONDS
    store.put("new", SessionRecord(turns=2))
    assert (store.get("old").turns, store.get("new").turns) == (0, 2)


def test_a_session_long_unused_is_forgotten_when_it_is_read(tmp_path: Path) -> None:
    """No other session need write first."""
    now = 0.0
    store = SessionStore(tmp_path / "s.json", lambda: now)
    calm = VibeState("manual", "calm", "[calm]")
    store.put("a", SessionRecord(turns=3, vibe=calm))
    now = RETENTION_SECONDS - 1
    assert store.seen("a", SessionView()).vibe == calm
    now = RETENTION_SECONDS
    assert store.get("a") == SessionRecord()
    assert store.seen("a", SessionView()) == SessionView()


def test_a_record_that_says_nothing_is_not_stored(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    store = SessionStore(path)
    store.put("a", SessionRecord(turns=3))
    store.put("a", SessionRecord())
    assert "a" not in path.read_text(encoding="utf-8").replace("sessions", "")


@pytest.mark.parametrize("text", ["{", "[]", '{"sessions": [{"session": "a"}]}'])
def test_a_file_that_holds_no_records_is_refused_and_kept(
    tmp_path: Path, text: str
) -> None:
    path = tmp_path / "s.json"
    path.write_text(text, encoding="utf-8")
    store = SessionStore(path)
    with pytest.raises(ValueError, match=r"s\.json"):
        store.put("b", SessionRecord(turns=1))
    assert path.read_text(encoding="utf-8") == text

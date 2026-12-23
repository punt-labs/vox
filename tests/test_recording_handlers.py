"""Tests for punt_vox.daemon.recording_handlers -- the recording route slice."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

from punt_vox.daemon import recording_handlers
from punt_vox.daemon.fetch_handler import FetchHandler
from punt_vox.daemon.play_handler import PlayHandler
from punt_vox.daemon.rec_handlers import RecRemoveHandler
from punt_vox.daemon.rec_list_handler import RecListHandler
from punt_vox.daemon.record_handler import RecordHandler
from punt_vox.daemon.recording_handlers import RecordingHandlers

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_handlers_returns_the_five_recording_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recording_handlers, "recordings_dir", lambda: tmp_path)
    routes = RecordingHandlers(Mock(), Mock(), Mock(), Mock(), Mock()).handlers()

    assert [type(routes[name]) for name in sorted(routes)] == [
        FetchHandler,
        PlayHandler,
        RecListHandler,
        RecRemoveHandler,
        RecordHandler,
    ]

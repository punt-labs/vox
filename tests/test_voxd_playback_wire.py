"""Tests for :class:`punt_vox.daemon.playback_wire.PlaybackWire`."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core import dirs, paths
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.playback_wire import PlaybackWire

_HOST = "/home/someone/private"


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point both data roots at isolated tmp directories; return the state root."""
    state_root = (tmp_path / "state").resolve()
    output_root = (tmp_path / "output").resolve()
    state_root.mkdir()
    output_root.mkdir()
    monkeypatch.setattr(paths, "user_state_dir", lambda: state_root)
    monkeypatch.setattr(dirs, "default_output_dir", lambda: output_root)
    return state_root


def _result(path: Path, rc: int = 0, stderr: str = "") -> PlaybackResult:
    return PlaybackResult(path=path, rc=rc, elapsed_s=1.5, stderr=stderr, ts=7.0)


def test_health_dict_relativizes_an_in_jail_file(state: Path) -> None:
    wire = PlaybackWire(_result(state / "recordings" / "hi.mp3"))
    assert wire.health_dict() == {
        "file": "recordings/hi.mp3",
        "rc": 0,
        "elapsed_s": 1.5,
        "stderr": "",
        "ts": 7.0,
    }


def test_health_dict_drops_an_out_of_jail_file(state: Path) -> None:
    assert state.is_dir()
    wire = PlaybackWire(_result(Path(f"{_HOST}/elsewhere.mp3")))
    assert wire.health_dict()["file"] is None


def test_health_dict_strips_host_paths_from_stderr(state: Path) -> None:
    assert state.is_dir()
    stderr = f"Invalid data found when processing {_HOST}/elsewhere.mp3"
    payload = PlaybackWire(_result(state / "a.mp3", stderr=stderr)).health_dict()
    assert payload["stderr"] == "Invalid data found when processing <path>"


def test_failure_detail_keeps_the_verdict_and_strips_paths(state: Path) -> None:
    result = _result(state / "a.mp3", rc=1, stderr=f"cannot open {_HOST}/x.mp3")
    assert result.failure_detail() == f"player exited rc=1: cannot open {_HOST}/x.mp3"
    assert PlaybackWire(result).failure_detail() == (
        "player exited rc=1: cannot open <path>"
    )


def test_repr_names_the_class(state: Path) -> None:
    assert repr(PlaybackWire(_result(state / "a.mp3"))).startswith("PlaybackWire(")

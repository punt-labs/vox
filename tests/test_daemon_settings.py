"""Tests for the daemon-wide settings file: how many parts a creation makes at once."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.daemon_settings import DaemonSettings

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, record: object) -> Path:
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


class TestPartsAtOnce:
    def test_default_is_three_without_a_file(self, tmp_path: Path) -> None:
        assert DaemonSettings.load(tmp_path / "settings.json").parts_at_once == 3

    def test_default_is_three_when_the_key_is_absent(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "settings.json", {})
        assert DaemonSettings.load(path).parts_at_once == 3

    @pytest.mark.parametrize("value", [3, 4, 5])
    def test_reads_a_value_in_range(self, tmp_path: Path, value: int) -> None:
        path = _write(tmp_path / "settings.json", {"parts_at_once": value})
        assert DaemonSettings.load(path).parts_at_once == value

    @pytest.mark.parametrize("value", [0, 2, 6, 99])
    def test_rejects_a_value_out_of_range(self, tmp_path: Path, value: int) -> None:
        path = _write(tmp_path / "settings.json", {"parts_at_once": value})
        with pytest.raises(ValueError, match="parts_at_once"):
            DaemonSettings.load(path)

    def test_rejects_a_non_integer(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "settings.json", {"parts_at_once": "four"})
        with pytest.raises(ValueError, match="parts_at_once"):
            DaemonSettings.load(path)

    def test_a_settings_path_that_is_a_directory_is_refused(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "settings.json"
        path.mkdir()
        with pytest.raises(OSError, match=r"settings\.json"):
            DaemonSettings.load(path)

    def test_rejects_a_malformed_file(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ValueError, match="settings"):
            DaemonSettings.load(path)

    def test_constructor_rejects_out_of_range(self) -> None:
        with pytest.raises(ValueError, match="parts_at_once"):
            DaemonSettings(parts_at_once=6)


class TestInstalled:
    def test_reads_settings_json_in_the_config_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(tmp_path / "settings.json", {"parts_at_once": 5})
        monkeypatch.setattr(
            "punt_vox.daemon.daemon_settings.config_dir", lambda: tmp_path
        )
        assert DaemonSettings.installed().parts_at_once == 5

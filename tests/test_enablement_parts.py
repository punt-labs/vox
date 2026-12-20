"""Tests for the grouped enablement files and markers."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from punt_vox.core.enablement_status import EffectiveEnablement, StateReader
from punt_vox.setup.enablement_files import ImportHost, Marker, SettingsFile
from punt_vox.setup.enablement_guards import GitignoreFile
from punt_vox.setup.enablement_parts import EnablementMarkers, ScopeFiles
from punt_vox.setup.vendored_ports import VendoredFiles

if TYPE_CHECKING:
    from pathlib import Path


def _files(tmp_path: Path, *, host_exists: bool, settings_exist: bool) -> ScopeFiles:
    host = MagicMock(spec=ImportHost)
    host.path = tmp_path / "CLAUDE.local.md"
    host.lock_path = tmp_path / "CLAUDE.local.md.lock"
    settings = MagicMock(spec=SettingsFile)
    settings.path = tmp_path / "settings.local.json"
    settings.lock_path = tmp_path / "settings.local.json.lock"
    if host_exists:
        host.path.write_text("")
    if settings_exist:
        settings.path.write_text("{}")
    return ScopeFiles(
        import_host=host,
        vendored=MagicMock(spec=VendoredFiles),
        settings=settings,
        gitignore=MagicMock(spec=GitignoreFile),
    )


def test_register_adds_the_import_before_the_rules() -> None:
    order: list[str] = []
    host = MagicMock(spec=ImportHost)
    host.register.side_effect = lambda: order.append("host")
    settings = MagicMock(spec=SettingsFile)
    settings.register.side_effect = lambda: order.append("settings")
    files = ScopeFiles(
        import_host=host,
        vendored=MagicMock(spec=VendoredFiles),
        settings=settings,
        gitignore=MagicMock(spec=GitignoreFile),
    )

    files.register()

    assert order == ["host", "settings"]


def test_lock_paths_names_both_writers(tmp_path: Path) -> None:
    files = _files(tmp_path, host_exists=False, settings_exist=False)

    assert files.lock_paths() == (
        tmp_path / "CLAUDE.local.md.lock",
        tmp_path / "settings.local.json.lock",
    )


def test_lock_paths_existing_only_leaves_out_an_absent_file(tmp_path: Path) -> None:
    files = _files(tmp_path, host_exists=False, settings_exist=True)

    assert files.lock_paths(existing_only=True) == (
        tmp_path / "settings.local.json.lock",
    )


def test_lock_paths_existing_only_with_nothing_present_is_empty(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path, host_exists=False, settings_exist=False)

    assert files.lock_paths(existing_only=True) == ()


def test_effective_asks_the_reader_about_the_repository(tmp_path: Path) -> None:
    state = MagicMock(spec=EffectiveEnablement)
    reader = MagicMock(spec=StateReader)
    reader.resolve.return_value = state
    marker = MagicMock(spec=Marker)
    markers = EnablementMarkers(
        own=marker,
        shared=marker,
        opt_out=MagicMock(spec=Marker),
        local_disabled=MagicMock(spec=Marker),
        reader=reader,
    )

    assert markers.effective(tmp_path) is state
    reader.resolve.assert_called_once_with(tmp_path)

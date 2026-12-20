"""Tests for RepoEnablements: which files each scope's machine is bound to."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from _installers import INSTALLERS

from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from pathlib import Path


def test_root_is_the_directory_it_was_given(tmp_path: Path) -> None:
    assert RepoEnablements(tmp_path, INSTALLERS).root == tmp_path


def test_project_scope_binds_the_shared_files(tmp_path: Path) -> None:
    machine = RepoEnablements(tmp_path, INSTALLERS).scoped("project")

    assert machine.root == tmp_path
    assert machine.marker_path == tmp_path / ".punt-labs" / "vox" / "enabled"
    assert machine.settings_path == tmp_path / ".claude" / "settings.json"
    assert machine.import_writer.path == tmp_path / "CLAUDE.md"


def test_local_scope_binds_the_personal_files(tmp_path: Path) -> None:
    machine = RepoEnablements(tmp_path, INSTALLERS).scoped("local")

    local = tmp_path / ".punt-labs" / "local" / "vox"
    assert machine.marker_path == local / "enabled"
    assert machine.settings_path == tmp_path / ".claude" / "settings.local.json"
    assert machine.import_writer.path == tmp_path / "CLAUDE.local.md"


def test_for_cwd_binds_the_enclosing_repository(tmp_path: Path) -> None:
    with patch(
        "punt_vox.setup.enablement_wiring.find_repo_root", return_value=tmp_path
    ):
        machine = RepoEnablements.for_cwd(INSTALLERS, "project")

    assert machine.root == tmp_path
    assert machine.settings_path == tmp_path / ".claude" / "settings.json"


def test_for_cwd_outside_a_repository_is_refused() -> None:
    with (
        patch("punt_vox.setup.enablement_wiring.find_repo_root", return_value=None),
        pytest.raises(ValueError, match="not inside a git repository"),
    ):
        RepoEnablements.for_cwd(INSTALLERS)

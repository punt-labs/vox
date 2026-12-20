"""Tests for ``GuideFiles`` -- the guide check run against the real files."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from _installers import INSTALLERS

from punt_vox.core.enablement_status import EffectiveEnablement
from punt_vox.setup.doctor_guide import GuideCheck
from punt_vox.setup.doctor_guide_files import GuideFiles
from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from pathlib import Path


def test_outside_a_repository_there_are_no_rows() -> None:
    with patch("punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None):
        assert GuideFiles(INSTALLERS).check() == []


def test_a_fresh_repository_reports_enablement_off(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    with patch(
        "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=tmp_path
    ):
        rows = GuideFiles(INSTALLERS).check()
    assert [row.message for row in rows] == ["enablement: off — absent"]


def test_the_check_reports_the_state_it_is_handed(tmp_path: Path) -> None:
    """``GuideCheck`` reads no marker: an empty repository handed "on" says on."""
    marker = tmp_path / ".punt-labs" / "vox" / "enabled"
    state = EffectiveEnablement(True, "enabled_project", marker)
    repo = RepoEnablements(tmp_path, INSTALLERS)
    rows = GuideCheck(repo, state, (), GuideFiles.packaged).run()
    assert rows[0].message == f"enablement: on — enabled_project ({marker})"


def test_the_check_binds_each_enabled_scope_through_the_repository(
    tmp_path: Path,
) -> None:
    """The guide rows come from the machine the repository object binds."""
    (tmp_path / ".git").mkdir()
    repo = RepoEnablements(tmp_path, INSTALLERS)
    repo.scoped("project").enable()
    state = EffectiveEnablement(True, "enabled_project", tmp_path)
    rows = GuideCheck(repo, state, ("project",), GuideFiles.packaged).run()
    assert [row.message.split(" — ")[0] for row in rows[1:]] == [
        "deposited guide: up to date",
        "import line: present in CLAUDE.md",
    ]

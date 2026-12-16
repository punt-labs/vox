"""Tests for ``GuideFiles`` -- the guide check run against the real files."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from punt_vox.doctor_guide import GuideCheck
from punt_vox.doctor_guide_files import GuideFiles
from punt_vox.enablement_state import EffectiveEnablement

if TYPE_CHECKING:
    from pathlib import Path


def test_outside_a_repository_there_are_no_rows() -> None:
    with patch("punt_vox.doctor_guide_files.find_repo_root", return_value=None):
        assert GuideFiles.check() == []


def test_a_fresh_repository_reports_enablement_off(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    with patch("punt_vox.doctor_guide_files.find_repo_root", return_value=tmp_path):
        rows = GuideFiles.check()
    assert [row.message for row in rows] == ["enablement: off — absent"]


def test_the_check_reports_the_state_it_is_handed(tmp_path: Path) -> None:
    """``GuideCheck`` reads no marker: an empty repository handed "on" says on."""
    marker = tmp_path / ".punt-labs" / "vox" / "enabled"
    state = EffectiveEnablement(True, "enabled_project", marker)
    rows = GuideCheck(tmp_path, state, (), GuideFiles.packaged).run()
    assert rows[0].message == f"enablement: on — enabled_project ({marker})"

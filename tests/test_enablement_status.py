"""Tests for the enablement value and the reader port that produces it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.enablement_state import EnablementState
from punt_vox.enablement_status import EffectiveEnablement
from punt_vox.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement_status import StateReader


def test_equal_enablements_hash_alike(tmp_path: Path) -> None:
    marker = tmp_path / "enabled"
    first = EffectiveEnablement(True, "enabled_local", marker)
    second = EffectiveEnablement(True, "enabled_local", marker)

    assert first == second
    assert len({first, second}) == 1


def test_the_shared_guide_does_not_load_unless_stated() -> None:
    assert EffectiveEnablement(False, "absent", None).shared_guide_loads is False


def test_the_disk_reader_satisfies_the_port(tmp_path: Path) -> None:
    reader: StateReader = EnablementState

    state = reader.resolve(tmp_path)

    assert state == EffectiveEnablement(False, "absent", None)


def test_enable_answers_with_what_the_reader_reads(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()

    state = RepoEnablements(tmp_path).scoped("project").enable()

    assert state == EnablementState.resolve(tmp_path)
    assert state.status == "enabled_project"

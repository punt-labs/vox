"""Tests for the enablement value and the reader port that produces it."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from _installers import INSTALLERS

from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.enablement_status import EffectiveEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from punt_vox.core.enablement_status import StateReader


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

    state = RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable()

    assert state == EnablementState.resolve(tmp_path)
    assert state.status == "enabled_project"


@final
class _SentinelReader:
    """A reader that answers every repository with one fixed enablement."""

    SENTINEL = EffectiveEnablement(True, "enabled_local", None)

    @classmethod
    def resolve(cls, repo_root: Path) -> EffectiveEnablement:
        assert repo_root.is_dir()
        return cls.SENTINEL


def test_every_transition_answers_with_the_injected_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The machine reads state only through the reader it was handed."""
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(
        "punt_vox.setup.enablement_wiring.EnablementState", _SentinelReader
    )
    machine = RepoEnablements(tmp_path, INSTALLERS).scoped("project")

    assert machine.effective_state is _SentinelReader.SENTINEL
    assert machine.enable() is _SentinelReader.SENTINEL
    assert machine.disable() is _SentinelReader.SENTINEL
    assert machine.purge() is _SentinelReader.SENTINEL

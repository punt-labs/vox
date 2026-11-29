"""Tests for punt_vox.hook_context_admission -- which repo opts a hook in."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from punt_vox.hook_context_admission import HookContextAdmission

pytestmark = pytest.mark.subprocess


def _repo(root: Path, *, enabled: bool) -> Path:
    """Create a real git repository, with vox's project marker when *enabled*."""
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--template=", str(root)], check=True)
    if enabled:
        marker = root / ".punt-labs" / "vox" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
    return root


def _admits(cwd: Path) -> bool:
    return HookContextAdmission({"session_id": "s", "cwd": str(cwd)}).enabled()


def test_enabled_repo_admits_hooks_from_its_subdirectories(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", enabled=True)
    (repo / "src").mkdir()
    assert _admits(repo / "src")


def test_nested_repo_is_not_enabled_by_the_repo_around_it(tmp_path: Path) -> None:
    outer = _repo(tmp_path / "outer", enabled=True)
    inner = _repo(outer / "scratch" / "inner", enabled=False)
    assert not _admits(inner)


def test_nested_repo_is_enabled_by_its_own_marker(tmp_path: Path) -> None:
    outer = _repo(tmp_path / "outer", enabled=False)
    inner = _repo(outer / "scratch" / "inner", enabled=True)
    assert _admits(inner)


def test_payload_without_cwd_is_not_admitted() -> None:
    assert not HookContextAdmission({"session_id": "s"}).enabled()

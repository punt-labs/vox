"""Tests for hook_context_admission: which repo opts a hook in."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from _git_sandbox import init_repo

from punt_vox.plugins.claude_code.hook_context_admission import HookContextAdmission


def _repo(root: Path, *, enabled: bool) -> Path:
    """Create a real git repository, with vox's project marker when *enabled*."""
    init_repo(root)
    if enabled:
        marker = root / ".punt-labs" / "vox" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
    return root


def _admits(cwd: Path) -> bool:
    return HookContextAdmission({"session_id": "s", "cwd": str(cwd)}).enabled()


@pytest.mark.subprocess
def test_enabled_repo_admits_hooks_from_its_subdirectories(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", enabled=True)
    (repo / "src").mkdir()
    assert _admits(repo / "src")


@pytest.mark.subprocess
def test_nested_repo_is_not_enabled_by_the_repo_around_it(tmp_path: Path) -> None:
    outer = _repo(tmp_path / "outer", enabled=True)
    inner = _repo(outer / "scratch" / "inner", enabled=False)
    assert not _admits(inner)


@pytest.mark.subprocess
def test_nested_repo_is_enabled_by_its_own_marker(tmp_path: Path) -> None:
    outer = _repo(tmp_path / "outer", enabled=False)
    inner = _repo(outer / "scratch" / "inner", enabled=True)
    assert _admits(inner)


def test_payload_without_cwd_is_not_admitted() -> None:
    assert not HookContextAdmission({"session_id": "s"}).enabled()


class TestOutsideAnyRepository:
    """With no repository found, the nearest ancestor with a marker decides.

    ``find_repo_root`` is pinned to ``None`` so the tests do not depend on
    whether pytest's temp root sits inside a checkout, and a marker inside
    ``tmp_path`` ends the walk before it can leave the test's directory.
    """

    @pytest.fixture(autouse=True)
    def _no_repository(self) -> Iterator[None]:
        def nowhere(_start: Path) -> None:
            return None

        with patch(
            "punt_vox.plugins.claude_code.hook_context_admission.find_repo_root",
            nowhere,
        ):
            yield

    @pytest.fixture
    def cwd(self, tmp_path: Path) -> Path:
        deep = tmp_path / "workspace" / "project" / "src"
        deep.mkdir(parents=True)
        return deep

    @staticmethod
    def _mark(directory: Path, marker: str) -> None:
        path = directory / ".punt-labs" / marker
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    @pytest.mark.parametrize("marker", ["vox/enabled", "local/vox/enabled"])
    def test_an_ancestors_enabled_marker_admits(self, cwd: Path, marker: str) -> None:
        self._mark(cwd.parents[1], marker)
        assert _admits(cwd)

    @pytest.mark.parametrize("marker", ["vox/opt-out", "local/vox/disabled"])
    def test_an_ancestors_off_marker_refuses(self, cwd: Path, marker: str) -> None:
        self._mark(cwd.parents[1], marker)
        assert not _admits(cwd)

    def test_the_nearest_marker_wins(self, cwd: Path) -> None:
        self._mark(cwd.parents[1], "vox/enabled")
        self._mark(cwd.parents[0], "vox/opt-out")
        assert not _admits(cwd)

    def test_a_dormant_directory_does_not_end_the_walk(self, cwd: Path) -> None:
        (cwd.parents[0] / ".punt-labs" / "vox").mkdir(parents=True)
        self._mark(cwd.parents[1], "vox/enabled")
        assert _admits(cwd)

    def test_no_marker_in_any_ancestor_refuses(self) -> None:
        """The walk runs out at the filesystem root and the hook is refused.

        The cwd need not exist, so it is placed under a top-level name that
        does not: every directory the walk visits is then absent except the
        filesystem root itself.  Wherever the suite runs, the only thing this
        depends on is that ``/`` carries no vox marker of its own.
        """
        nowhere = Path("/vox-test-no-such-top-level-directory/project/src")
        assert not nowhere.parents[1].exists()
        assert not _admits(nowhere)

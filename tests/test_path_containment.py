"""Tests for containment by directory identity (``Containment``)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from punt_vox.core.path_containment import Containment


def test_a_path_below_the_directory_is_held_and_made_relative(tmp_path: Path) -> None:
    target = tmp_path / "docs" / "AGENTS.md"
    contained = Containment(tmp_path)
    assert contained.holds(target)
    assert contained.relative(target) == Path("docs") / "AGENTS.md"


def test_a_path_beside_the_directory_is_not_held(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    contained = Containment(repo)
    assert not contained.holds(tmp_path / "victim.txt")
    with pytest.raises(ValueError, match="not inside"):
        contained.relative(tmp_path / "victim.txt")


def test_a_sibling_sharing_the_name_prefix_is_not_held(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo2").mkdir()
    assert not Containment(tmp_path / "repo").holds(tmp_path / "repo2" / "a.md")


@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="needs /proc")
def test_another_spelling_of_the_directory_is_held_by_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/proc/self/cwd`` is the repository under a name that is not its path."""
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    monkeypatch.chdir(repo)
    alias = Path("/proc/self/cwd") / "docs" / "AGENTS.md"

    contained = Containment(repo)

    assert not alias.is_relative_to(repo.resolve())
    assert contained.holds(alias)
    assert contained.relative(alias) == Path("docs") / "AGENTS.md"


@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="needs /proc")
def test_another_directory_under_the_same_alias_is_not_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert not Containment(repo).holds(Path("/proc/self/cwd") / "a.md")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_directory_the_user_cannot_read_still_holds_its_members(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "sub").chmod(0o300)
    try:
        assert Containment(repo).holds(repo / "sub" / "AGENTS.md")
    finally:
        (repo / "sub").chmod(0o700)


@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="needs /proc")
def test_an_alias_of_the_directory_itself_is_held_as_the_dot_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    alias = Path("/proc/self/cwd")

    assert Containment(repo).holds(alias)
    assert Containment(repo).relative(alias) == Path()

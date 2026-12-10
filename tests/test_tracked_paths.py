"""Tests for TrackedPaths: index questions under every spelling the disk opens."""

from __future__ import annotations

from pathlib import Path

import pytest
from _git_sandbox import commit_all, git, init_repo

from punt_vox.rooted_git import RootedGit
from punt_vox.tracked_paths import TrackedPaths

pytestmark = pytest.mark.subprocess


def _repo(tmp_path: Path, *, ignorecase: bool = False) -> Path:
    repo = init_repo(tmp_path / "repo")
    tracked = repo / "Docs" / "Notes.md"
    tracked.parent.mkdir()
    tracked.write_text("keep me\n", encoding="utf-8")
    commit_all(repo)
    git(repo, "config", "core.ignorecase", str(ignorecase).lower())
    return repo


@pytest.mark.parametrize("ignorecase", [False, True])
def test_the_exact_spelling_is_tracked(tmp_path: Path, ignorecase: bool) -> None:
    paths = TrackedPaths(RootedGit(_repo(tmp_path, ignorecase=ignorecase)))
    assert paths.tracks("Docs/Notes.md")


@pytest.mark.parametrize("ignorecase", [False, True])
def test_another_case_in_any_component_is_tracked_whatever_git_says_of_case(
    tmp_path: Path, ignorecase: bool
) -> None:
    """core.ignorecase is configuration, not a reading of the disk."""
    paths = TrackedPaths(RootedGit(_repo(tmp_path, ignorecase=ignorecase)))
    assert paths.tracks("docs/NOTES.md")
    assert paths.holds("DOCS")


@pytest.mark.parametrize("ignorecase", [False, True])
def test_a_directory_and_the_root_hold_the_file(
    tmp_path: Path, ignorecase: bool
) -> None:
    paths = TrackedPaths(RootedGit(_repo(tmp_path, ignorecase=ignorecase)))
    assert paths.holds("Docs")
    assert paths.holds(".")
    assert not paths.holds("Doc")


def test_a_prefix_of_a_name_is_not_a_directory_that_holds_it(tmp_path: Path) -> None:
    paths = TrackedPaths(RootedGit(_repo(tmp_path)))
    assert not paths.holds("doc")
    assert not paths.tracks("docs/notes")


def test_a_name_differing_in_case_and_normal_form_is_tracked(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    blob = git(repo, "hash-object", "-w", "--stdin").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},café.md")
    paths = TrackedPaths(RootedGit(repo))
    assert paths.tracks("CAFÉ.md")


def test_a_carriage_return_in_a_tracked_name_is_kept(tmp_path: Path) -> None:
    """Git's output is bytes; no newline translation may rewrite a name."""
    repo = _repo(tmp_path)
    blob = git(repo, "hash-object", "-w", "--stdin").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},notes\rx.md")
    paths = TrackedPaths(RootedGit(repo))
    assert paths.tracks("notes\rx.md")
    assert not paths.tracks("notes\nx.md")

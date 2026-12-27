"""DiskFiles compares a checkout's files with the record in the repository."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from _host_tools import GIT

from punt_vox.core.rooted_git import RootedGit
from punt_vox.daemon.workers.branch_status import DiskFiles

pytestmark = pytest.mark.subprocess


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("orig\n")
    (path / "run.sh").write_text("#!/bin/sh\n")
    (path / "run.sh").chmod(0o755)
    _git(path, "add", ".")
    _git(path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "r")
    return path


def test_a_files_blob_and_mode_are_what_git_would_record(repo: Path) -> None:
    git = RootedGit(repo)
    staged = _git(repo, "ls-files", "-s", "--", "run.sh").split()

    assert DiskFiles.blob(git, repo / "run.sh") == (staged[0], staged[1])


def test_a_symlink_is_recorded_by_its_target_text(repo: Path) -> None:
    (repo / "link").symlink_to("a.txt")

    mode, _blob = DiskFiles.blob(RootedGit(repo), repo / "link")

    assert mode == "120000"


def test_a_directory_matching_the_commit_has_no_foreign_files(
    repo: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "a.txt").write_text("orig\n")

    assert DiskFiles(RootedGit(repo), copy).foreign("HEAD") == []


def test_an_edited_an_untracked_and_a_truncated_file_are_foreign(
    repo: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "a.txt").write_text("edited\n")
    (copy / "new.txt").write_text("mine\n")
    (copy / "run.sh").write_text("")

    foreign = DiskFiles(RootedGit(repo), copy).foreign("HEAD")

    assert foreign == ["a.txt", "new.txt", "run.sh"]


def test_an_untracked_empty_file_is_debris(repo: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "empty").write_text("")

    assert DiskFiles(RootedGit(repo), copy).foreign("HEAD") == []


def test_a_clean_assume_unchanged_file_hides_nothing(repo: Path) -> None:
    _git(repo, "update-index", "--assume-unchanged", "a.txt")

    assert not DiskFiles(RootedGit(repo), repo).hides_edits()


def test_an_assume_unchanged_edit_is_hidden_no_longer(repo: Path) -> None:
    _git(repo, "update-index", "--assume-unchanged", "a.txt")
    (repo / "a.txt").write_text("edited\n")

    assert DiskFiles(RootedGit(repo), repo).hides_edits()

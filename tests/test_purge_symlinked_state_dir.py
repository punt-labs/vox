"""Tests that a personal purge never deletes tracked files through a link.

When ``.punt-labs`` is a symlink to a directory the repository tracks, the
local scope's ``.punt-labs/local/vox`` is that directory's ``local/vox``.  Git
sees the tracked files only under the link's target, so a purge must judge the
resolved path, or ``ls-files`` finds nothing and ``rmtree`` deletes committed
work through the link.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from _git_sandbox import commit_all, git, init_repo
from typer.testing import CliRunner

from punt_vox.__main__ import app

_TRACKED = {
    "shared/keep.md": b"kept at the top of the linked directory\n",
    "shared/local/vox/notes.md": b"committed notes under the purge target\n",
    "shared/local/vox/deep/plan.md": b"a committed file one level down\n",
}


@pytest.fixture
def linked_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a committed repo whose ``.punt-labs`` links to tracked ``shared/``."""
    # A commit hook runs the suite with GIT_DIR set to the repository being
    # committed; vox's own git calls must see this test's repository instead.
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    repo = init_repo(tmp_path / "repo")
    for relative, content in _TRACKED.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (repo / ".punt-labs").symlink_to("shared", target_is_directory=True)
    commit_all(repo)
    monkeypatch.chdir(repo)
    return repo


def _state(repo: Path) -> dict[str, bytes | str]:
    """Return the link's target and the bytes of every file git tracks.

    A tracked file the purge deleted reads as ``"missing"``, so the failure
    is an assertion naming it rather than an error from the snapshot.
    """
    files: dict[str, bytes | str] = {
        name: path.read_bytes() if path.is_file() else "missing"
        for name in git(repo, "ls-files", "-z").split("\0")
        if name and not (path := repo / name).is_symlink()
    }
    files[".punt-labs -> "] = str((repo / ".punt-labs").readlink())
    return files


def test_the_fixture_tracks_the_files_under_the_link_target(linked_repo: Path) -> None:
    tracked = set(git(linked_repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    assert tracked == {".punt-labs", *_TRACKED}


def test_local_purge_through_a_linked_state_dir_is_refused(linked_repo: Path) -> None:
    result = CliRunner().invoke(app, ["disable", "--purge", "--scope", "local"])

    assert result.exit_code != 0
    # The entries are named as git ls-files prints them, in index order, so
    # the user can find them; the resolved target is where the index has them.
    named = "'shared/local/vox/deep/plan.md', 'shared/local/vox/notes.md'"
    assert f"contains git-tracked files {named}" in result.output
    assert str(linked_repo / ".punt-labs" / "local" / "vox") in result.output


def test_a_refused_purge_leaves_the_link_and_tracked_files_identical(
    linked_repo: Path,
) -> None:
    before = _state(linked_repo)

    CliRunner().invoke(app, ["disable", "--purge", "--scope", "local"])

    assert (linked_repo / ".punt-labs").is_symlink()
    assert _state(linked_repo) == before

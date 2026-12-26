"""Tests for punt_vox.core.local_state_ignore -- keeping vox.local.md out of commits."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from _git_sandbox import break_head, commit_all, git, git_failure, init_repo

from punt_vox.core.local_state_ignore import ensure_local_state_ignored
from punt_vox.core.rooted_git import GitError

pytestmark = pytest.mark.subprocess

_RULE = ".punt-labs/**/*.local.*"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


def _own(base: Path) -> Path:
    return base / ".punt-labs" / "vox"


def test_adds_the_rules_when_git_says_the_state_is_not_ignored(repo: Path) -> None:
    ensure_local_state_ignored(repo, _own(repo))
    assert _RULE in (repo / ".gitignore").read_text().splitlines()


def test_writes_nothing_when_git_already_ignores_the_state(repo: Path) -> None:
    (repo / ".gitignore").write_text("*.local.*\n")
    ensure_local_state_ignored(repo, _own(repo))
    assert (repo / ".gitignore").read_text() == "*.local.*\n"


def test_rules_for_a_config_below_the_top_land_beside_that_config(repo: Path) -> None:
    app = repo / "packages" / "app"
    app.mkdir(parents=True)
    ensure_local_state_ignored(repo, _own(app))
    assert _RULE in (app / ".gitignore").read_text().splitlines()
    assert not (repo / ".gitignore").exists()


def test_a_repository_git_cannot_read_raises_and_gets_no_rule(repo: Path) -> None:
    break_head(repo)
    with pytest.raises(GitError, match=git_failure(repo, "check-ignore")):
        ensure_local_state_ignored(repo, _own(repo))
    assert not (repo / ".gitignore").exists()


def test_a_rule_that_re_includes_the_state_raises_naming_both_files(
    repo: Path,
) -> None:
    deeper = repo / ".punt-labs" / ".gitignore"
    deeper.parent.mkdir()
    deeper.write_text("!vox.local.md\n")
    with pytest.raises(ValueError, match="still not ignored") as failure:
        ensure_local_state_ignored(repo, _own(repo))
    assert str(_own(repo) / "vox.local.md") in str(failure.value)
    assert str(repo / ".gitignore") in str(failure.value)


def test_a_gitignore_that_cannot_be_edited_raises_naming_it(
    repo: Path, tmp_path: Path
) -> None:
    (repo / ".gitignore").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="symlink") as failure:
        ensure_local_state_ignored(repo, _own(repo))
    assert str(repo / ".gitignore") in str(failure.value)


def test_a_committed_local_state_file_gets_no_rule_and_no_complaint(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A repo that tracks vox.local.md chose to; git never ignores a tracked file."""
    local = _own(repo) / "vox.local.md"
    local.parent.mkdir(parents=True)
    local.write_text("---\n---\n")
    commit_all(repo)

    with caplog.at_level(logging.INFO, logger="punt_vox.core.local_state_ignore"):
        ensure_local_state_ignored(repo, _own(repo))
        ensure_local_state_ignored(repo, _own(repo))

    assert not (repo / ".gitignore").exists()
    assert git(repo, "status", "--short", "-uall") == ""
    assert [record.levelno for record in caplog.records] == [logging.INFO] * 2
    assert str(local) in caplog.text
    assert "tracked in git" in caplog.text


def test_adding_the_rules_is_logged_with_the_file_that_changed(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (repo / ".gitignore").write_text("build/\n")
    commit_all(repo)

    with caplog.at_level(logging.INFO, logger="punt_vox.core.local_state_ignore"):
        ensure_local_state_ignored(repo, _own(repo))
        ensure_local_state_ignored(repo, _own(repo))

    assert git(repo, "status", "--short") == " M .gitignore\n"
    (record,) = caplog.records
    assert record.levelno == logging.INFO
    assert str(repo / ".gitignore") in record.getMessage()


def test_a_bracketed_directory_is_not_mistaken_for_a_tracked_neighbour(
    repo: Path,
) -> None:
    """``app[1]`` is a directory name, not a pattern that matches ``app1``."""
    neighbour = _own(repo / "packages" / "app1") / "vox.local.md"
    neighbour.parent.mkdir(parents=True)
    neighbour.write_text("---\n---\n")
    commit_all(repo)
    bracketed = repo / "packages" / "app[1]"
    bracketed.mkdir()

    ensure_local_state_ignored(repo, _own(bracketed))

    assert _RULE in (bracketed / ".gitignore").read_text().splitlines()
    ignored = git(repo, "status", "--short", "--ignored", "-uall")
    assert "packages/app1" not in ignored


def test_a_tracked_case_variant_of_the_state_is_refused_naming_it(repo: Path) -> None:
    """Only the exact spelling is the repository's choice; a variant is in doubt."""
    blob = git(repo, "hash-object", "-w", "--stdin").strip()
    variant = ".punt-labs/vox/VOX.local.md"
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{variant}")
    with pytest.raises(ValueError, match=f"tracked in git as '{variant}'"):
        ensure_local_state_ignored(repo, _own(repo))
    assert not (repo / ".gitignore").exists()

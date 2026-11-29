"""Tests for punt_vox.local_state_ignore -- keeping vox.local.md out of commits."""

from __future__ import annotations

from pathlib import Path

import pytest
from _git_sandbox import break_head, init_repo

from punt_vox.local_state_ignore import LocalStateIgnore
from punt_vox.rooted_git import GitError

pytestmark = pytest.mark.subprocess

_RULE = ".punt-labs/**/*.local.*"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


def _own(base: Path) -> Path:
    return base / ".punt-labs" / "vox"


def test_adds_the_rules_when_git_says_the_state_is_not_ignored(repo: Path) -> None:
    LocalStateIgnore(repo, _own(repo)).ensure()
    assert _RULE in (repo / ".gitignore").read_text().splitlines()


def test_writes_nothing_when_git_already_ignores_the_state(repo: Path) -> None:
    (repo / ".gitignore").write_text("*.local.*\n")
    LocalStateIgnore(repo, _own(repo)).ensure()
    assert (repo / ".gitignore").read_text() == "*.local.*\n"


def test_rules_for_a_config_below_the_top_land_beside_that_config(repo: Path) -> None:
    app = repo / "packages" / "app"
    app.mkdir(parents=True)
    LocalStateIgnore(repo, _own(app)).ensure()
    assert _RULE in (app / ".gitignore").read_text().splitlines()
    assert not (repo / ".gitignore").exists()


def test_a_repository_git_cannot_read_raises_and_gets_no_rule(repo: Path) -> None:
    break_head(repo)
    with pytest.raises(GitError, match="not a git repository"):
        LocalStateIgnore(repo, _own(repo)).ensure()
    assert not (repo / ".gitignore").exists()


def test_a_rule_that_re_includes_the_state_raises_naming_both_files(
    repo: Path,
) -> None:
    deeper = repo / ".punt-labs" / ".gitignore"
    deeper.parent.mkdir()
    deeper.write_text("!vox.local.md\n")
    with pytest.raises(ValueError, match="still not ignored") as failure:
        LocalStateIgnore(repo, _own(repo)).ensure()
    assert str(_own(repo) / "vox.local.md") in str(failure.value)
    assert str(repo / ".gitignore") in str(failure.value)


def test_a_gitignore_that_cannot_be_edited_raises_naming_it(
    repo: Path, tmp_path: Path
) -> None:
    (repo / ".gitignore").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="symlink") as failure:
        LocalStateIgnore(repo, _own(repo)).ensure()
    assert str(repo / ".gitignore") in str(failure.value)

"""Tests for punt_vox.rooted_git -- git confined to one repository root."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from punt_vox.rooted_git import RootedGit


def _init(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--template=", str(root)], check=True)
    return root


@pytest.mark.subprocess
class TestRun:
    def test_answers_for_a_repository_at_the_root(self, tmp_path: Path) -> None:
        repo = _init(tmp_path / "repo")
        shown = RootedGit(repo).run("rev-parse", "--show-toplevel")
        assert shown.returncode == 0
        assert Path(shown.stdout.strip()) == repo.resolve()

    def test_answers_for_a_repository_nested_in_another(self, tmp_path: Path) -> None:
        inner = _init(_init(tmp_path / "outer") / "scratch" / "inner")
        shown = RootedGit(inner).run("rev-parse", "--show-toplevel")
        assert Path(shown.stdout.strip()) == inner.resolve()

    def test_fails_rather_than_answer_for_an_enclosing_repository(
        self, tmp_path: Path
    ) -> None:
        inner = _init(tmp_path / "outer") / "inner"
        (inner / ".git").mkdir(parents=True)
        shown = RootedGit(inner).run("rev-parse", "--show-toplevel")
        assert shown.returncode != 0
        assert not shown.stdout

    def test_fails_rather_than_answer_for_a_repository_the_environment_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outer = _init(tmp_path / "outer")
        inner = outer / "inner"
        (inner / ".git").mkdir(parents=True)
        monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(outer))
        shown = RootedGit(inner).run("rev-parse", "--absolute-git-dir")
        assert shown.returncode != 0
        assert not shown.stdout

    def test_answers_for_the_root_whatever_repository_the_environment_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = _init(tmp_path / "elsewhere")
        repo = _init(tmp_path / "repo")
        monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
        monkeypatch.setenv("GIT_INDEX_FILE", str(elsewhere / ".git" / "index"))
        shown = RootedGit(repo).run("rev-parse", "--absolute-git-dir")
        assert Path(shown.stdout.strip()) == (repo / ".git").resolve()

    def test_drops_every_variable_git_calls_repository_local(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Git's own list is the oracle, so a new variable fails this test."""
        listed = subprocess.run(
            ["git", "rev-parse", "--local-env-vars"],
            cwd=_init(tmp_path / "repo"),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
        for name in listed:
            monkeypatch.setenv(name, "set-by-the-caller")
        monkeypatch.setenv("VOX_UNRELATED", "kept")
        seen: list[dict[str, str]] = []

        def record(
            argv: list[str], *, env: dict[str, str], **_options: object
        ) -> subprocess.CompletedProcess[str]:
            seen.append(env)
            return subprocess.CompletedProcess(argv, 0, "", "")

        with patch("punt_vox.rooted_git.subprocess.run", record):
            RootedGit(tmp_path / "repo").run("status")
        (env,) = seen
        assert listed
        assert not set(listed) & set(env)
        assert env["VOX_UNRELATED"] == "kept"

    def test_reaches_the_root_through_a_symlink(self, tmp_path: Path) -> None:
        repo = _init(tmp_path / "repo")
        link = tmp_path / "link"
        link.symlink_to(repo, target_is_directory=True)
        git = RootedGit(link)
        assert git.root == repo.resolve()
        assert git.run("rev-parse", "--git-dir").returncode == 0


class TestEnvironment:
    def test_keeps_the_callers_own_ceilings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", "/srv/builds")
        seen: list[str] = []

        def record(
            argv: list[str], *, env: dict[str, str], **_options: object
        ) -> subprocess.CompletedProcess[str]:
            seen.append(env["GIT_CEILING_DIRECTORIES"])
            return subprocess.CompletedProcess(argv, 0, "", "")

        with patch("punt_vox.rooted_git.subprocess.run", record):
            RootedGit(tmp_path / "repo").run("status")
        (ceilings,) = seen
        assert ceilings.split(os.pathsep) == [
            str(tmp_path.resolve()),
            "/srv/builds",
        ]

    def test_missing_git_is_a_clear_error(self, tmp_path: Path) -> None:
        def nowhere(_name: str) -> None:
            return None

        with (
            patch("punt_vox.rooted_git.shutil.which", nowhere),
            pytest.raises(ValueError, match="git executable not found"),
        ):
            RootedGit(tmp_path).run("status")

"""Tests for punt_vox.core.rooted_git -- git confined to one repository root."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from _git_sandbox import (
    git,
    git_failure,
    init_repo,
    repo_with_bad_head,
    repo_with_corrupt_index,
    stale_gitfile,
)

from punt_vox.core.rooted_git import GitError, RootedGit


def _empty_git_dir(root: Path) -> Path:
    (root / ".git").mkdir(parents=True)
    return root


def _toplevel(root: Path) -> Path:
    return Path(RootedGit(root).output("rev-parse", "--show-toplevel").strip())


@pytest.mark.subprocess
class TestWhichRepositoryAnswers:
    def test_the_repository_at_the_root(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        assert _toplevel(repo) == repo.resolve()

    def test_a_repository_nested_in_another(self, tmp_path: Path) -> None:
        inner = init_repo(init_repo(tmp_path / "outer") / "scratch" / "inner")
        assert _toplevel(inner) == inner.resolve()

    def test_never_an_enclosing_repository(self, tmp_path: Path) -> None:
        inner = _empty_git_dir(init_repo(tmp_path / "outer") / "inner")
        with pytest.raises(GitError, match=git_failure(inner, "rev-parse")):
            _toplevel(inner)

    def test_never_a_repository_the_environment_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outer = init_repo(tmp_path / "outer")
        inner = _empty_git_dir(outer / "inner")
        monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(outer))
        with pytest.raises(GitError, match=git_failure(inner, "rev-parse")):
            _toplevel(inner)

    def test_the_root_whatever_repository_the_environment_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = init_repo(tmp_path / "elsewhere")
        repo = init_repo(tmp_path / "repo")
        monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
        monkeypatch.setenv("GIT_INDEX_FILE", str(elsewhere / ".git" / "index"))
        shown = RootedGit(repo).output("rev-parse", "--absolute-git-dir")
        assert Path(shown.strip()) == (repo / ".git").resolve()

    def test_the_root_reached_through_a_symlink(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        link = tmp_path / "link"
        link.symlink_to(repo, target_is_directory=True)
        assert RootedGit(link).root == repo.resolve()
        assert _toplevel(link) == repo.resolve()


@pytest.mark.subprocess
class TestConfigFromTheEnvironment:
    """Config the caller gives git (``git -c``) reaches it, and cannot move it."""

    @staticmethod
    def _count(settings: dict[str, str]) -> dict[str, str]:
        numbered = {"GIT_CONFIG_COUNT": str(len(settings))}
        for index, (key, value) in enumerate(settings.items()):
            numbered[f"GIT_CONFIG_KEY_{index}"] = key
            numbered[f"GIT_CONFIG_VALUE_{index}"] = value
        return numbered

    @staticmethod
    def _parameters(settings: dict[str, str]) -> dict[str, str]:
        pairs = " ".join(f"'{key}={value}'" for key, value in settings.items())
        return {"GIT_CONFIG_PARAMETERS": pairs}

    @pytest.mark.parametrize("variables", [_count, _parameters])
    def test_cannot_select_another_work_tree_or_repository(
        self,
        tmp_path: Path,
        variables: Callable[[dict[str, str]], dict[str, str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo = init_repo(tmp_path / "repo")
        other = init_repo(tmp_path / "other")
        settings = {"core.worktree": str(other), "core.bare": "true"}
        for name, value in variables(settings).items():
            monkeypatch.setenv(name, value)
        answers = RootedGit(repo)
        assert _toplevel(repo) == repo.resolve()
        git_dir = answers.output("rev-parse", "--absolute-git-dir").strip()
        assert Path(git_dir) == (repo / ".git").resolve()
        assert answers.output("rev-parse", "--is-bare-repository") == "false\n"

    @pytest.mark.parametrize("variables", [_count, _parameters])
    def test_an_excludes_file_given_that_way_decides_what_is_ignored(
        self,
        tmp_path: Path,
        variables: Callable[[dict[str, str]], dict[str, str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo = init_repo(tmp_path / "repo")
        excludes = tmp_path / "my-excludes"
        excludes.write_text("*.scratch\n", encoding="utf-8")
        answers = RootedGit(repo)
        assert not answers.says("check-ignore", "-q", "--", "notes.scratch")
        for name, value in variables({"core.excludesFile": str(excludes)}).items():
            monkeypatch.setenv(name, value)
        assert answers.says("check-ignore", "-q", "--", "notes.scratch")


@pytest.mark.subprocess
class TestAnswers:
    """Git exits 0 for yes, 1 for no, and anything else when it cannot say."""

    def test_says_yes_and_no(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
        answers = RootedGit(repo)
        assert answers.says("check-ignore", "-q", "--", "build/out.o")
        assert not answers.says("check-ignore", "-q", "--", "src/main.c")

    @pytest.mark.parametrize(
        "broken",
        [repo_with_bad_head, repo_with_corrupt_index, stale_gitfile, _empty_git_dir],
        ids=["bad-head", "corrupt-index", "stale-gitfile", "empty-git-dir"],
    )
    def test_a_repository_git_cannot_read_is_an_error_not_a_no(
        self, tmp_path: Path, broken: Callable[[Path], Path]
    ) -> None:
        """The error is vox's, naming subcommand and root, and carries git's words."""
        root = broken(tmp_path / "repo")
        answers = RootedGit(root)
        with pytest.raises(GitError, match=git_failure(root, "check-ignore")):
            answers.says("check-ignore", "-q", "--", "notes.txt")
        with pytest.raises(GitError, match=git_failure(root, "ls-files")):
            answers.output("ls-files", "--", ".")

    def test_output_is_what_git_printed(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        (repo / "tracked.txt").write_text("x\n", encoding="utf-8")
        git(repo, "add", "tracked.txt")
        assert RootedGit(repo).output("ls-files", "--", ".") == "tracked.txt\n"

    def test_output_treats_a_no_as_an_error(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        with pytest.raises(GitError, match="ls-files"):
            RootedGit(repo).output("ls-files", "--error-unmatch", "--", "absent.txt")

    def test_reply_is_what_git_printed_with_a_yes_or_a_no(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text("*.o\n!keep.o\n", encoding="utf-8")
        answers = RootedGit(repo)
        ask = ("check-ignore", "-v", "-n", "--")
        assert answers.reply(*ask, "out.o") == ".gitignore:1:*.o\tout.o\n"
        assert answers.reply(*ask, "keep.o") == ".gitignore:2:!keep.o\tkeep.o\n"

    def test_reply_is_an_error_when_git_cannot_answer(self, tmp_path: Path) -> None:
        root = repo_with_bad_head(tmp_path / "repo")
        with pytest.raises(GitError, match=git_failure(root, "check-ignore")):
            RootedGit(root).reply("check-ignore", "-v", "-n", "--", "notes.txt")


class TestRun:
    def test_keeps_the_callers_own_ceilings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", "/srv/builds")
        (env,) = self._environments(tmp_path / "repo")
        assert env["GIT_CEILING_DIRECTORIES"].split(os.pathsep) == [
            str(tmp_path.resolve()),
            "/srv/builds",
        ]

    @pytest.mark.subprocess
    def test_drops_every_repository_variable_git_lists_but_the_callers_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Git's own list is the oracle, so a new variable fails this test."""
        listed = git(init_repo(tmp_path / "repo"), "rev-parse", "--local-env-vars")
        for name in listed.split():
            monkeypatch.setenv(name, "set-by-the-caller")
        monkeypatch.setenv("VOX_UNRELATED", "kept")
        (env,) = self._environments(tmp_path / "repo")
        kept = {"GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
        assert kept < set(listed.split())
        assert set(listed.split()) & set(env) == kept
        assert env["VOX_UNRELATED"] == "kept"

    def test_drops_the_callers_pathspec_settings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        names = {
            "GIT_LITERAL_PATHSPECS",
            "GIT_GLOB_PATHSPECS",
            "GIT_NOGLOB_PATHSPECS",
            "GIT_ICASE_PATHSPECS",
        }
        for name in names:
            monkeypatch.setenv(name, "1")
        (env,) = self._environments(tmp_path / "repo")
        assert not names & set(env)

    def test_a_failure_names_the_subcommand_not_an_option_before_it(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "not-a-repo"
        root.mkdir()
        with pytest.raises(GitError, match=git_failure(root, "ls-files")):
            RootedGit(root).output("--literal-pathspecs", "ls-files", "--", "x")

    def test_missing_git_is_a_clear_error(self, tmp_path: Path) -> None:
        def nowhere(_name: str) -> None:
            return None

        with (
            patch("punt_vox.core.rooted_git.shutil.which", nowhere),
            pytest.raises(GitError, match="git executable not found"),
        ):
            RootedGit(tmp_path).output("status")

    def test_a_git_that_never_answers_is_an_error_naming_the_wait(
        self, tmp_path: Path
    ) -> None:
        waits: list[float] = []

        def hang(
            argv: list[str], *, timeout: float, **_options: object
        ) -> subprocess.CompletedProcess[bytes]:
            waits.append(timeout)
            raise subprocess.TimeoutExpired(argv, timeout)

        with (
            patch("punt_vox.core.rooted_git.subprocess.run", hang),
            pytest.raises(GitError, match=r"no answer within 20 s") as failure,
        ):
            RootedGit(tmp_path).says("check-ignore", "-q", "--", "notes.txt")
        assert waits == [20]
        assert str(tmp_path.resolve()) in str(failure.value)
        assert "check-ignore" in str(failure.value)

    @staticmethod
    def _environments(root: Path) -> list[dict[str, str]]:
        """Return the environment of each git process a question starts."""
        seen: list[dict[str, str]] = []

        def record(
            argv: list[str], *, env: dict[str, str], **_options: object
        ) -> subprocess.CompletedProcess[bytes]:
            seen.append(env)
            # Git's streams arrive as bytes, as subprocess.run captures them.
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        with patch("punt_vox.core.rooted_git.subprocess.run", record):
            RootedGit(root).output("status")
        return seen

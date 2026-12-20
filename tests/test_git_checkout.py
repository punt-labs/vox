"""Tests for punt_vox.core.git_checkout -- repo naming from git metadata."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from punt_vox.core.dirs import find_repo_name
from punt_vox.core.git_checkout import GitCheckout, GitLayoutError


def _linked(tmp_path: Path, common: Path, folder: str) -> Path:
    """Make a linked worktree *folder* whose admin dir lives under *common*."""
    gitdir = common / "worktrees" / folder
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    work = tmp_path / folder
    work.mkdir()
    (work / ".git").write_text(f"gitdir: {gitdir}\n")
    return work


class TestRepoName:
    def test_plain_repo_uses_its_folder_name(self, tmp_path: Path) -> None:
        (tmp_path / "vox" / ".git").mkdir(parents=True)
        assert find_repo_name(tmp_path / "vox") == "vox"

    def test_subdirectory_resolves_the_enclosing_repo(self, tmp_path: Path) -> None:
        (tmp_path / "vox" / ".git").mkdir(parents=True)
        (tmp_path / "vox" / "src").mkdir()
        assert find_repo_name(tmp_path / "vox" / "src") == "vox"

    def test_not_in_a_repo_is_none(self, tmp_path: Path) -> None:
        # /tmp has no .git above it; tmp_path itself sits inside the checkout.
        import tempfile

        with tempfile.TemporaryDirectory(dir="/tmp") as plain:
            assert find_repo_name(Path(plain)) is None

    def test_linked_worktree_uses_the_repo_not_its_folder(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature-folder")
        assert find_repo_name(work) == "vox"

    def test_bare_repo_common_dir_drops_the_git_suffix(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "vox.git", "elsewhere")
        assert find_repo_name(work) == "vox"

    def test_dot_bare_layout_takes_the_parent_name(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "proj" / ".bare", "main")
        assert find_repo_name(work) == "proj"

    def test_checkout_folder_named_dot_git_keeps_its_full_name(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "project.git" / ".git").mkdir(parents=True)
        assert find_repo_name(tmp_path / "project.git") == "project.git"


class TestNaming:
    def test_hidden_bare_repo_keeps_its_own_name(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "folder" / ".project.git", "main")
        assert find_repo_name(work) == ".project"

    def test_whitespace_in_a_directory_name_survives_the_gitdir_file(
        self, tmp_path: Path
    ) -> None:
        gitdir = tmp_path / "vox" / ".git" / "worktrees" / "feature "
        gitdir.mkdir(parents=True)
        (gitdir / "commondir").write_text("../..\n")
        work = tmp_path / "w"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {gitdir}\r\n")
        assert find_repo_name(work) == "vox"

    def test_whitespace_in_a_directory_name_survives_the_commondir_file(
        self, tmp_path: Path
    ) -> None:
        common = tmp_path / "my repo "
        gitdir = tmp_path / "admin"
        gitdir.mkdir()
        common.mkdir()
        (gitdir / "commondir").write_text(f"{common}\n")
        work = tmp_path / "w"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {gitdir}\n")
        assert find_repo_name(work) == "my repo "


class TestPointerText:
    @pytest.mark.parametrize(
        "text", ["gitdir:", "gitdir:\n", "gitdir: \n", "gitdir:\r\n"]
    )
    def test_an_empty_gitdir_pointer_is_refused(
        self, tmp_path: Path, text: str
    ) -> None:
        (tmp_path / ".git").write_text(text)
        with pytest.raises(GitLayoutError, match="gitdir empty"):
            GitCheckout(tmp_path).repo_name()

    @pytest.mark.parametrize("text", ["", "\n", "\r\n"])
    def test_an_empty_commondir_pointer_is_refused(
        self, tmp_path: Path, text: str
    ) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature")
        marker = tmp_path / "vox" / ".git" / "worktrees" / "feature" / "commondir"
        marker.write_text(text)
        with pytest.raises(GitLayoutError, match="commondir empty"):
            GitCheckout(work).repo_name()

    @pytest.mark.parametrize("ending", ["\n\n", "\r", "\r\n", "\n\r\n"])
    def test_every_trailing_cr_and_lf_is_dropped_from_commondir(
        self, tmp_path: Path, ending: str
    ) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature")
        marker = tmp_path / "vox" / ".git" / "worktrees" / "feature" / "commondir"
        marker.write_text("../.." + ending, newline="")
        assert find_repo_name(work) == "vox"

    @pytest.mark.parametrize("ending", ["\n\n", "\r", "\r\n\r\n"])
    def test_every_trailing_cr_and_lf_is_dropped_from_the_gitdir_file(
        self, tmp_path: Path, ending: str
    ) -> None:
        gitdir = tmp_path / "vox" / ".git" / "worktrees" / "feature"
        gitdir.mkdir(parents=True)
        (gitdir / "commondir").write_text("../..\n")
        work = tmp_path / "w"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {gitdir}{ending}", newline="")
        assert find_repo_name(work) == "vox"


class TestBareNames:
    def test_a_name_of_only_dots_after_stripping_is_not_used(
        self, tmp_path: Path
    ) -> None:
        work = _linked(tmp_path, tmp_path / "folder" / "..git", "main")
        assert find_repo_name(work) == "folder"

    @pytest.mark.parametrize(
        ("common", "expected"), [(".git.git", ".git"), ("a.git.git", "a.git")]
    )
    def test_doubled_suffix_strips_once(
        self, tmp_path: Path, common: str, expected: str
    ) -> None:
        work = _linked(tmp_path, tmp_path / "folder" / common, "main")
        assert find_repo_name(work) == expected


class TestFailuresDoNotGuess:
    def test_dangling_commondir_symlink_is_unreadable(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature")
        marker = tmp_path / "vox" / ".git" / "worktrees" / "feature" / "commondir"
        marker.unlink()
        marker.symlink_to(tmp_path / "nowhere")
        with pytest.raises(GitLayoutError, match="commondir unreadable"):
            GitCheckout(work).repo_name()

    @staticmethod
    def _name(root: Path) -> str:
        return GitCheckout(root).repo_name()

    def test_dangling_gitdir(self, tmp_path: Path) -> None:
        work = tmp_path / "feature"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {tmp_path / 'gone'}\n")
        with pytest.raises(GitLayoutError, match="gitdir missing"):
            self._name(work)

    def test_file_without_gitdir_prefix(self, tmp_path: Path) -> None:
        (tmp_path / ".git").write_text("hello\n")
        with pytest.raises(GitLayoutError, match="not a gitdir file"):
            self._name(tmp_path)

    def test_unreadable_gitdir_file(self, tmp_path: Path) -> None:
        dot_git = tmp_path / ".git"
        dot_git.write_text("gitdir: x\n")
        dot_git.chmod(0)
        try:
            with pytest.raises(GitLayoutError, match="gitdir unreadable"):
                self._name(tmp_path)
        finally:
            dot_git.chmod(0o600)

    def test_unreadable_commondir(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature")
        marker = tmp_path / "vox" / ".git" / "worktrees" / "feature" / "commondir"
        marker.chmod(0)
        try:
            with pytest.raises(GitLayoutError, match="gitdir unreadable"):
                self._name(work)
        finally:
            marker.chmod(0o600)

    def test_dangling_commondir(self, tmp_path: Path) -> None:
        work = _linked(tmp_path, tmp_path / "vox" / ".git", "feature")
        marker = tmp_path / "vox" / ".git" / "worktrees" / "feature" / "commondir"
        marker.write_text("../../nowhere\n")
        with pytest.raises(GitLayoutError, match="commondir missing"):
            self._name(work)

    def test_nul_in_the_gitdir_pointer(self, tmp_path: Path) -> None:
        (tmp_path / ".git").write_text("gitdir: a\x00b\n")
        with pytest.raises(GitLayoutError):
            self._name(tmp_path)

    def test_a_fifo_named_dot_git_does_not_block(self, tmp_path: Path) -> None:
        os.mkfifo(tmp_path / ".git")
        with pytest.raises(GitLayoutError, match="not a gitdir file"):
            self._name(tmp_path)

    def test_huge_gitdir_file_is_read_in_bounded_form(self, tmp_path: Path) -> None:
        (tmp_path / ".git").write_text("gitdir: " + "x" * 5_000_000)
        with pytest.raises(GitLayoutError, match=r"gitdir (missing|unreadable)"):
            self._name(tmp_path)

"""Tests for TrackedConfig: a directory's own vox.md, else the global one."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.config import ConfigStore
from punt_vox.core.frontmatter import Frontmatter
from punt_vox.core.tracked_config import TrackedConfig

if TYPE_CHECKING:
    from pathlib import Path


def _tracked(tmp_path: Path, *, own_exists: bool) -> tuple[TrackedConfig, Frontmatter]:
    own = Frontmatter(tmp_path / "repo" / "vox.md")
    inherited = Frontmatter(tmp_path / "global" / "vox.md")
    if own_exists:
        own.path.parent.mkdir(parents=True)
        own.path.write_text("---\nprovider: openai\n---\n")
    return TrackedConfig(own, inherited), inherited


class TestSource:
    def test_the_directorys_own_file_wins_when_it_exists(self, tmp_path: Path) -> None:
        tracked, _ = _tracked(tmp_path, own_exists=True)

        assert tracked.source() is tracked.own

    def test_the_inherited_file_is_the_fallback_when_there_is_none(
        self, tmp_path: Path
    ) -> None:
        tracked, inherited = _tracked(tmp_path, own_exists=False)

        assert tracked.source() is inherited

    def test_the_fallback_ends_once_the_directory_gains_a_file(
        self, tmp_path: Path
    ) -> None:
        tracked, inherited = _tracked(tmp_path, own_exists=False)
        assert tracked.source() is inherited

        tracked.own.path.parent.mkdir(parents=True)
        tracked.own.path.write_text("---\nprovider: openai\n---\n")

        assert tracked.source() is tracked.own


class TestOwn:
    def test_writes_target_the_directorys_own_file_never_the_inherited_one(
        self, tmp_path: Path
    ) -> None:
        tracked, inherited = _tracked(tmp_path, own_exists=False)

        assert tracked.own.path == tmp_path / "repo" / "vox.md"
        assert tracked.own.path != inherited.path


class TestUnprobeableOwnFile:
    def test_an_untraversable_symlink_target_counts_as_absent(
        self, tmp_path: Path
    ) -> None:
        """A vox.md link into a directory the user cannot enter must not abort."""
        sealed = tmp_path / "sealed"
        sealed.mkdir()
        (sealed / "vox.md").write_text("---\nprovider: openai\n---\n")
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir()
        (repo_dir / "vox.md").symlink_to(sealed / "vox.md")
        (repo_dir / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
        inherited = Frontmatter(tmp_path / "global" / "vox.md")
        tracked = TrackedConfig(Frontmatter(repo_dir / "vox.md"), inherited)
        sealed.chmod(0o000)
        try:
            source = tracked.source()
            cfg = ConfigStore(repo_dir).read()
        finally:
            sealed.chmod(0o700)

        assert source is inherited
        assert cfg.notify == "y"

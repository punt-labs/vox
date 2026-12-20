"""A lenient read reports what it passed over; a strict read refuses it."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.config import ConfigStore
from punt_vox.core.config_unreadable_error import ConfigUnreadableError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_UNCLOSED = '---\nnotify: "c"\n'


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """Return an empty repo config directory."""
    repo = tmp_path / "repo" / ".punt-labs" / "vox"
    repo.mkdir(parents=True)
    return repo


@pytest.fixture
def sealed_link(tmp_path: Path, config_dir: Path) -> Iterator[Path]:
    """Make the repo's vox.md a symlink into a directory nobody can enter."""
    if os.geteuid() == 0:
        pytest.skip("root can enter any directory")
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    (sealed / "vox.md").write_text('---\nprovider: "polly"\n---\n')
    (config_dir / "vox.md").symlink_to(sealed / "vox.md")
    (config_dir / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
    sealed.chmod(0o000)
    yield config_dir / "vox.md"
    sealed.chmod(0o700)


class TestUnclosedBlock:
    def test_a_block_reported_unreadable_is_not_parsed(self, config_dir: Path) -> None:
        (config_dir / "vox.local.md").write_text(_UNCLOSED)

        cfg, reason = ConfigStore.read_reporting(config_dir)

        assert (reason is not None, cfg.notify != "c") == (True, True)


class TestUnprobeableOwnFile:
    def test_status_reports_the_probe_that_failed(
        self, config_dir: Path, sealed_link: Path
    ) -> None:
        _, reason = ConfigStore.read_reporting(config_dir)

        assert reason is not None
        assert str(sealed_link) in reason

    def test_a_strict_read_refuses_instead_of_using_the_global_file(
        self, config_dir: Path, sealed_link: Path
    ) -> None:
        with pytest.raises(ConfigUnreadableError, match=r"vox\.md"):
            ConfigStore(config_dir).read(strict=True)

    def test_a_strict_field_read_refuses_too(
        self, config_dir: Path, sealed_link: Path
    ) -> None:
        with pytest.raises(ConfigUnreadableError, match=r"vox\.md"):
            ConfigStore(config_dir).read_field("provider", strict=True)


class TestInheritedMainCheckoutFile:
    def test_an_unreadable_inherited_file_shows_in_the_reason(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "vox"
        (main / ".git").mkdir(parents=True)
        gitdir = main / ".git" / "worktrees" / "agent-1"
        gitdir.mkdir(parents=True)
        (gitdir / "commondir").write_text("../..\n")
        work = tmp_path / "agent-1"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {gitdir}\n")
        main_dir = main / ".punt-labs" / "vox"
        main_dir.mkdir(parents=True)
        (main_dir / "vox.local.md").write_bytes(b'---\nnotify: "\xff"\n---\n')
        work_dir = work / ".punt-labs" / "vox"
        work_dir.mkdir(parents=True)
        (work_dir / "vox.md").write_text('---\nprovider: "polly"\n---\n')

        _, reason = ConfigStore.read_reporting(work_dir)

        assert reason is not None
        assert str(main_dir / "vox.local.md") in reason

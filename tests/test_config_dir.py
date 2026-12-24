"""Tests for ConfigDir: where the MCP server reads settings from cwd."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.core import dirs
from punt_vox.core.dirs import (
    find_config_dir as real_find_config_dir,
    writable_config_dir as real_writable_config_dir,
)
from punt_vox.mcp.config_dir import ConfigDir

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def real_dirs(outside_repo: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Undo the hermetic redirect: real lookups, a bounded walk, a tmp global dir.

    Returns the walk's root (the cwd) and the stand-in global config dir.
    """
    global_dir = outside_repo / "home" / ".punt-labs" / "vox"
    monkeypatch.setattr(dirs, "find_config_dir", real_find_config_dir)
    monkeypatch.setattr(dirs, "writable_config_dir", real_writable_config_dir)
    monkeypatch.setattr(dirs, "_global_config_dir", lambda: global_dir)
    monkeypatch.chdir(outside_repo)
    return outside_repo, global_dir


class TestResolve:
    """``ConfigDir.resolve`` is the directory a read from cwd uses."""

    def test_finds_the_nearest_config_above_cwd(
        self, real_dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _ = real_dirs
        config_dir = root / ".punt-labs" / "vox"
        config_dir.mkdir(parents=True)
        (config_dir / "vox.md").write_text("---\nnotify: y\n---\n")
        nested = root / "a" / "b"
        nested.mkdir(parents=True)
        monkeypatch.chdir(nested)

        assert ConfigDir.resolve() == config_dir.resolve()

    def test_falls_back_to_the_global_dir_without_a_config(
        self, real_dirs: tuple[Path, Path]
    ) -> None:
        _, global_dir = real_dirs

        assert ConfigDir.resolve() == global_dir

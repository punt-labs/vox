"""A new file's mode follows whether it is personal or shared, not the umask."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from punt_vox.core.new_file_mode import NewFileMode
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport
from punt_vox.plugins.claude_code.settings_registration import SettingsRegistration
from punt_vox.setup.tool_owned_file import ToolOwnedFile

_IMPORT = "@.punt-labs/vox/CLAUDE.md"


@pytest.fixture
def strict_umask() -> Iterator[None]:
    """Run the test under umask 077, as a user who keeps new files private does."""
    before = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(before)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.local.md",
        ".claude/settings.local.json",
        ".punt-labs/local/vox/CLAUDE.md",
        ".punt-labs/local/vox/enabled",
        "docs/NOTES.local.txt",
    ],
)
def test_a_personal_path_is_private(path: str) -> None:
    assert NewFileMode.for_path(Path("/repo") / path) == 0o600


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.md",
        "AGENTS.md",
        ".claude/settings.json",
        ".punt-labs/vox/CLAUDE.md",
        ".punt-labs/vox/enabled",
        ".punt-labs/local-notes/CLAUDE.md",
    ],
)
def test_a_shared_path_is_readable(path: str) -> None:
    assert NewFileMode.for_path(Path("/repo") / path) == 0o644


def test_the_modes_are_the_two_named_permission_sets() -> None:
    assert {mode.name: int(mode) for mode in NewFileMode} == {
        "SHARED": 0o644,
        "PERSONAL": 0o600,
    }


@pytest.mark.usefixtures("strict_umask")
@pytest.mark.parametrize("mode", [0o600, 0o644, 0o640])
def test_replace_text_makes_a_new_file_with_the_mode_asked(
    tmp_path: Path, mode: int
) -> None:
    with PinnedDirectory.opened(tmp_path) as directory:
        directory.replace_text("new.txt", "x\n", new_file_mode=mode)
    assert _mode(tmp_path / "new.txt") == mode


@pytest.mark.usefixtures("strict_umask")
def test_settings_local_json_stays_private_under_umask_077(tmp_path: Path) -> None:
    path = tmp_path / ".claude" / "settings.local.json"
    SettingsRegistration(path, {"allow": ("Bash(vox:*)",)}).register()
    assert _mode(path) == 0o600


@pytest.mark.usefixtures("strict_umask")
def test_settings_json_is_shared_under_umask_077(tmp_path: Path) -> None:
    path = tmp_path / ".claude" / "settings.json"
    SettingsRegistration(path, {"allow": ("Bash(vox:*)",)}).register()
    assert _mode(path) == 0o644


@pytest.mark.usefixtures("strict_umask")
def test_claude_local_md_stays_private_under_umask_077(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.local.md"
    ClaudeMdImport(host, _IMPORT).register()
    assert _mode(host) == 0o600


@pytest.mark.usefixtures("strict_umask")
def test_claude_md_is_shared_under_umask_077(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    ClaudeMdImport(host, _IMPORT).register()
    assert _mode(host) == 0o644


@pytest.mark.usefixtures("strict_umask")
def test_a_tool_owned_file_under_the_local_tree_is_private(tmp_path: Path) -> None:
    path = tmp_path / ".punt-labs" / "local" / "vox" / "enabled"
    ToolOwnedFile(path, tmp_path).write("on\n")
    assert _mode(path) == 0o600


@pytest.mark.usefixtures("strict_umask")
def test_a_tool_owned_file_under_the_shared_tree_is_readable(tmp_path: Path) -> None:
    path = tmp_path / ".punt-labs" / "vox" / "enabled"
    ToolOwnedFile(path, tmp_path).write("on\n")
    assert _mode(path) == 0o644

"""Tests for ``InstallSite`` -- where an installer places one scope's files."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from punt_vox.core.host_rule import HostRule
from punt_vox.setup.plugin_contract import InstallSite


def _check(path: Path) -> None:
    """Accept every destination; the test only needs a callable to carry."""


def _asked() -> tuple[Path, ...]:
    return (Path("/repo/.git/info/exclude"),)


def test_path_is_relative_to_the_repository_root(tmp_path: Path) -> None:
    site = InstallSite(tmp_path, "project", HostRule())
    assert site.path(PurePosixPath(".claude/settings.json")) == (
        tmp_path / ".claude" / "settings.json"
    )


def test_rule_with_puts_the_owned_file_first_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    directories = (tmp_path / ".punt-labs" / "vox",)
    vox_file = tmp_path / ".gitignore"
    rule = HostRule(directories, (vox_file,), _check, _asked)
    site = InstallSite(tmp_path, "local", rule)
    owned = tmp_path / ".claude" / "settings.local.json"

    combined = site.rule_with(owned)

    assert combined.files == (owned, vox_file)
    assert combined.directories == directories
    assert combined.verify is _check
    assert combined.asked_files is _asked


def test_rule_with_leaves_the_site_rule_unchanged(tmp_path: Path) -> None:
    rule = HostRule(files=(tmp_path / ".gitignore",))
    site = InstallSite(tmp_path, "project", rule)
    site.rule_with(tmp_path / "CLAUDE.md")
    assert site.rule is rule
    assert rule.files == (tmp_path / ".gitignore",)

"""Tests for ClaudeCodeInstaller: the import host and settings file of each scope."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.core.host_rule import HostRule
from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport
from punt_vox.plugins.claude_code.installer import ClaudeCodeInstaller
from punt_vox.plugins.claude_code.settings_registration import SettingsRegistration
from punt_vox.setup.plugin_contract import InstallSite

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.enablement_status import EnablementScope


@pytest.mark.parametrize(
    ("scope", "host", "line", "settings"),
    [
        ("project", "CLAUDE.md", "@.punt-labs/vox/CLAUDE.md", "settings.json"),
        (
            "local",
            "CLAUDE.local.md",
            "@.punt-labs/local/vox/CLAUDE.md",
            "settings.local.json",
        ),
    ],
)
def test_each_scope_names_its_claude_code_files(
    tmp_path: Path, scope: EnablementScope, host: str, line: str, settings: str
) -> None:
    files = ClaudeCodeInstaller().files(InstallSite(tmp_path, scope, HostRule()))

    assert isinstance(files.import_host, ClaudeMdImport)
    assert isinstance(files.settings, SettingsRegistration)
    assert files.import_host.path == tmp_path / host
    assert files.import_host.import_line == line
    assert files.settings.path == tmp_path / ".claude" / settings


def test_the_host_may_not_land_on_the_settings_file(tmp_path: Path) -> None:
    """The settings file joins the files vox owns, ahead of the ones it was given."""
    gitignore = tmp_path / ".gitignore"
    site = InstallSite(tmp_path, "project", HostRule((tmp_path / "d",), (gitignore,)))
    files = ClaudeCodeInstaller().files(site)
    link = tmp_path / "CLAUDE.md"
    link.symlink_to(files.settings.path)

    with pytest.raises(ValueError, match=r"settings\.json"):
        files.import_host.register()

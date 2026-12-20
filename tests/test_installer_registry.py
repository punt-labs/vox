"""Tests for InstallerRegistry: installers by tool name, an unknown name refused."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _installers import INSTALLERS

from punt_vox.plugins.claude_code.installer import ClaudeCodeInstaller
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.installer_registry import InstallerMissingError, InstallerRegistry

if TYPE_CHECKING:
    from pathlib import Path


def test_a_registered_installer_is_found_by_its_name() -> None:
    registry = InstallerRegistry()
    installer = ClaudeCodeInstaller()
    registry.register("claude-code", installer)
    assert registry.installer("claude-code") is installer


def test_an_unknown_name_is_refused_and_names_what_is_registered() -> None:
    registry = InstallerRegistry()
    registry.register("claude-code", ClaudeCodeInstaller())
    with pytest.raises(
        InstallerMissingError, match=r"'cursor' \(registered: claude-code\)"
    ):
        registry.installer("cursor")


def test_an_empty_registry_says_nothing_is_registered() -> None:
    with pytest.raises(InstallerMissingError, match=r"registered: none"):
        InstallerRegistry().installer(InstallerRegistry.DEFAULT)


def test_a_name_cannot_be_registered_twice() -> None:
    registry = InstallerRegistry()
    registry.register("claude-code", ClaudeCodeInstaller())
    with pytest.raises(ValueError, match="already registered: claude-code"):
        registry.register("claude-code", ClaudeCodeInstaller())


def test_the_vox_registry_holds_claude_code_under_the_default_name() -> None:
    installer = INSTALLERS.installer(InstallerRegistry.DEFAULT)
    assert isinstance(installer, ClaudeCodeInstaller)


def test_enablement_without_the_tool_installer_fails_loudly(tmp_path: Path) -> None:
    """A registry missing the tool must not enable vox with no import or settings."""
    with pytest.raises(InstallerMissingError, match="claude-code"):
        RepoEnablements(tmp_path, InstallerRegistry())
    assert list(tmp_path.iterdir()) == []

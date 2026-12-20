"""Tests for ``installer_registry`` -- the registry every ``vox`` entry point gets."""

from __future__ import annotations

from punt_vox.cli_installers import installer_registry
from punt_vox.plugins.claude_code.installer import ClaudeCodeInstaller
from punt_vox.setup.installer_registry import InstallerRegistry


def test_the_default_tool_is_claude_code() -> None:
    installer = installer_registry().installer(InstallerRegistry.DEFAULT)
    assert isinstance(installer, ClaudeCodeInstaller)


def test_each_call_returns_a_fresh_registry() -> None:
    first = installer_registry()
    second = installer_registry()
    assert first is not second
    assert first.installer(InstallerRegistry.DEFAULT) is not second.installer(
        InstallerRegistry.DEFAULT
    )

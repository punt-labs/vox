"""Fill the installer registry: the one place a tool's plugin is imported.

``vox enable``, ``vox disable``, ``vox doctor`` and ``vox mcp`` (for the
``mic:enablement`` tool) all receive the registry built here. Enablement looks
an installer up by name, so adding a tool is a line here and a plugin package,
never an import in ``setup``.
"""

from __future__ import annotations

from punt_vox.plugins.claude_code.installer import ClaudeCodeInstaller
from punt_vox.setup.installer_registry import InstallerRegistry

__all__ = ["installer_registry"]


def installer_registry() -> InstallerRegistry:
    """Return a registry holding every installer vox ships."""
    registry = InstallerRegistry()
    registry.register(InstallerRegistry.DEFAULT, ClaudeCodeInstaller())
    return registry

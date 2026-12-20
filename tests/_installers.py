"""The installer registry ``vox`` builds, shared by tests that enable a repository.

Tests use the same builder ``cli_entry`` uses, so they exercise the Claude Code
installer enablement finds in production, not a stand-in.
"""

from __future__ import annotations

from punt_vox.cli_installers import installer_registry

INSTALLERS = installer_registry()

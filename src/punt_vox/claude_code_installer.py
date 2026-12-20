"""Claude Code's installer: ``CLAUDE.md`` imports the guide, settings list the rules.

The shared scope writes ``CLAUDE.md`` and ``.claude/settings.json``, which every
clone carries; the personal scope writes ``CLAUDE.local.md`` and
``.claude/settings.local.json``, which git ignores.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.claude_md import ClaudeMdImport
from punt_vox.plugin_contract import ToolFiles
from punt_vox.settings_registration import SettingsRegistration

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.enablement_status import EnablementScope
    from punt_vox.plugin_contract import InstallSite

__all__ = ["ClaudeCodeInstaller"]


@final
@dataclass(frozen=True, slots=True)
class _ScopeLayout:
    """Where one scope's Claude Code files sit, relative to the repository root."""

    host: PurePosixPath
    import_line: str
    settings: PurePosixPath

    def files(self, site: InstallSite) -> ToolFiles:
        """Return this scope's import host and settings file under *site*.

        The host may not land on the settings file either: vox rewrites that
        file itself, so a host linked to it would be written twice.
        """
        settings = SettingsRegistration(site.path(self.settings))
        host = ClaudeMdImport(
            site.path(self.host), self.import_line, site.rule_with(settings.path)
        )
        return ToolFiles(import_host=host, settings=settings)


@final
class ClaudeCodeInstaller:
    """Name the Claude Code files that carry vox's import line and permissions."""

    _LAYOUTS: ClassVar[Mapping[EnablementScope, _ScopeLayout]] = {
        "project": _ScopeLayout(
            PurePosixPath("CLAUDE.md"),
            "@.punt-labs/vox/CLAUDE.md",
            PurePosixPath(".claude/settings.json"),
        ),
        "local": _ScopeLayout(
            PurePosixPath("CLAUDE.local.md"),
            "@.punt-labs/local/vox/CLAUDE.md",
            PurePosixPath(".claude/settings.local.json"),
        ),
    }

    __slots__ = ("_layouts",)

    _layouts: Mapping[EnablementScope, _ScopeLayout]

    def __new__(cls) -> Self:
        """Create the installer with the layout of each scope."""
        self = super().__new__(cls)
        self._layouts = cls._LAYOUTS
        return self

    def files(self, site: InstallSite) -> ToolFiles:
        """Return the import host and settings file of *site*'s scope."""
        return self._layouts[site.scope].files(site)

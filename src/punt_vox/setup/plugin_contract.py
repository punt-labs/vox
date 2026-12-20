"""The contract between enablement and the AI tools vox installs into.

Enablement writes vox's own files -- the markers, the deposited guide, the
``.gitignore`` entry -- the same way for every tool. Two files differ per tool:
the one that imports the guide and the one that lists vox's permissions. An
:class:`Installer` names those two for a scope; each then writes, removes and
checks vox's entries in it (:class:`~punt_vox.setup.enablement_files.ImportHost`,
:class:`~punt_vox.setup.enablement_files.SettingsFile`).

Enablement finds an installer by name in an
:class:`~punt_vox.setup.installer_registry.InstallerRegistry` that ``vox`` fills at
start-up, so nothing in enablement imports a tool's plugin.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, final

if TYPE_CHECKING:
    from pathlib import Path, PurePath

    from punt_vox.core.enablement_status import EnablementScope
    from punt_vox.core.host_rule import HostRule
    from punt_vox.setup.enablement_files import ImportHost, SettingsFile

__all__ = ["InstallSite", "Installer", "ToolFiles"]


@final
@dataclass(frozen=True, slots=True)
class InstallSite:
    """Where an installer places its files: one scope of one repository.

    *rule* names the files and directories vox writes itself, and the check a
    personal-scope destination must pass. The tool's import host may land on
    none of them; the installer adds its own settings file to the rule.
    """

    root: Path
    scope: EnablementScope
    rule: HostRule

    def path(self, relative: PurePath) -> Path:
        """Return the file at *relative* under the repository root."""
        return self.root / relative

    def rule_with(self, owned: Path) -> HostRule:
        """Return :attr:`rule` with the tool's own *owned* file ahead of vox's."""
        return replace(self.rule, files=(owned, *self.rule.files))


@final
@dataclass(frozen=True, slots=True)
class ToolFiles:
    """The two files one tool needs vox's entries in, for one scope."""

    import_host: ImportHost
    settings: SettingsFile


class Installer(Protocol):
    """Name the files that write, remove and check what one AI tool needs."""

    def files(self, site: InstallSite) -> ToolFiles:
        """Return the tool's import host and settings file at *site*."""
        ...

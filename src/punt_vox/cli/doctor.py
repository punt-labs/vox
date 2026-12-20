"""Present Vox diagnostic results on the CLI."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.setup.doctor import DoctorCheck
from punt_vox.setup.doctor_result import CheckResults

if TYPE_CHECKING:
    from punt_vox.client.sync import VoxClientSync
    from punt_vox.core.output_formatter import OutputFormatter
    from punt_vox.setup.installer_registry import InstallerRegistry


@final
class DoctorCli:
    """Render a doctor run and map failed checks to a CLI exit."""

    __slots__ = ("_check", "_formatter")

    _check: DoctorCheck
    _formatter: OutputFormatter

    def __new__(
        cls,
        formatter: OutputFormatter,
        client: VoxClientSync,
        installers: InstallerRegistry,
    ) -> Self:
        """Check *installers* and the daemon via *client*; write to *formatter*."""
        self = super().__new__(cls)
        self._check = DoctorCheck(installers, client=client)
        self._formatter = formatter
        return self

    def emit(self) -> None:
        """Emit diagnostics in the selected output mode.

        Raises:
            typer.Exit: If any required check fails.
        """
        payload, text = CheckResults(self._check.run_all()).format()
        self._formatter.emit(payload, text)
        if payload.get("failed", 0):
            raise typer.Exit(code=1)

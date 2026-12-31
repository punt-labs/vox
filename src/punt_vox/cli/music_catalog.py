"""The ``vox music`` verbs that copy and delete saved programs: ``get``, ``remove``.

They act on the catalog and report no state of what plays, so they share nothing
with the playback verbs they sit beside in the Typer group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.cli.guard import CliGuard
from punt_vox.client.catalog_gateway import ClientCatalogGateway
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.types.programs.control import not_blank

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.cli.output_formatter import OutputFormatter
    from punt_vox.core.catalog_gateway import CatalogGateway

__all__ = ["CatalogCli", "SavedProgram", "given"]


def given(param: typer.CallbackParam, value: str | None) -> str | None:
    """Return *value* (None: the user gave none); a blank one is a usage error.

    Raises:
        typer.BadParameter: If the value is blank.
    """
    if value is None:
        return None
    try:
        return not_blank(value, param.name or "value")
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


SavedProgram = Annotated[
    str, typer.Argument(help="Id or name of a program.", callback=given)
]
"""The argument of each verb that acts on one saved program."""


@final
class CatalogCli:
    """Export and delete saved programs.

    A humble object: every verb crosses to ``voxd`` through the catalog gateway,
    which arrives as a factory called per invocation so a caller that re-points
    the daemon connection between calls is honoured on the next one.
    """

    __slots__ = ("_formatter", "_gateway_factory", "_guard")
    _formatter: OutputFormatter
    _gateway_factory: Callable[[], CatalogGateway]
    _guard: CliGuard

    def __new__(
        cls,
        formatter: OutputFormatter,
        gateway_factory: Callable[[], CatalogGateway] | None = None,
    ) -> Self:
        """Create a catalog cli; the output flags arrive via OutputCommand."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._gateway_factory = gateway_factory or cls._default_gateway
        self._guard = CliGuard(formatter)
        return self

    @staticmethod
    def _default_gateway() -> CatalogGateway:
        """Build the production catalog gateway -- a fresh client per command."""
        return ClientCatalogGateway(VoxClientSync())

    def get(
        self,
        program: SavedProgram,
        directory: Annotated[
            str,
            typer.Argument(metavar="DIR", help="Directory to copy it into."),
        ],
    ) -> None:
        """Copy a program into DIR, as a directory of its tracks.

        A track whose file is gone from voxd is skipped and named.

        Exit code 0: the copy was written.

        Example: vox music get "Night Drive" ~/Music
        """
        export = self._guard.run(
            lambda: self._gateway_factory().get(program, directory)
        )
        self._formatter.emit(export.payload(), export.summary())

    def remove(self, program: SavedProgram) -> None:
        """Delete a program; if it is being made or playing, that stops first.

        Exit code 0: the program is gone.
        """
        self._guard.run(lambda: self._gateway_factory().remove(program))
        self._formatter.emit({"removed": program}, f"removed {program}")

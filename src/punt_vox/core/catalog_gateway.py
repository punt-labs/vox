"""The operations on saved albums that ``vox music get`` and ``remove`` call.

Distinct from :class:`~punt_vox.core.program_gateway.ProgramGateway`, which
creates and plays programs. Each surface is a thin adapter over this Protocol;
production backs it with
:class:`~punt_vox.client.catalog_gateway.ClientCatalogGateway` (WebSocket to
``voxd``), while a test injects an in-memory fake. The daemon owns the catalog
and every path decision.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from punt_vox.core.types.export_result import ExportResult

__all__ = ["CatalogGateway"]


@runtime_checkable
class CatalogGateway(Protocol):
    """Copy and delete saved albums, each named by its id or its name."""

    def get(self, program: str, directory: str) -> ExportResult:
        """Copy *program* into *directory*; return the export and its skips."""
        ...

    def remove(self, program: str) -> None:
        """Delete *program*; if it is being made or playing, that stops first."""
        ...

"""The music tools that copy and delete saved albums."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.control import not_blank
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.catalog_gateway import CatalogGateway

__all__ = ["CatalogVerbs"]


@final
class CatalogVerbs:
    """Export and delete saved albums."""

    __slots__ = ("_gateway_factory",)
    _gateway_factory: Callable[[], CatalogGateway]

    def __new__(cls, gateway_factory: Callable[[], CatalogGateway]) -> Self:
        """Create the catalog verbs; the factory is called again on every use."""
        self = super().__new__(cls)
        self._gateway_factory = gateway_factory
        return self

    def get(self, program: str, directory: str) -> str:
        """Copy a saved album into a directory, as a directory of its tracks.

        Args:
            program: The id or name of the album.
            directory: The directory to copy it into, on this machine.

        Returns:
            JSON string: ``{"album_id", "path"}``, with ``missing`` naming the
            tracks skipped because their files are gone from voxd, or an
            ``{"error": ...}`` envelope.
        """
        try:
            name = not_blank(program, "program")
            export = self._gateway_factory().get(name, directory)
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps(export.payload())

    def remove(self, program: str) -> str:
        """Delete a saved album; if it is being made or playing, that stops first.

        Args:
            program: The id or name of the album.

        Returns:
            JSON string: ``{"removed"}``, or an ``{"error": ...}`` envelope.
        """
        try:
            self._gateway_factory().remove(not_blank(program, "program"))
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps({"removed": program})

"""The production :class:`CatalogGateway` -- a WebSocket adapter over ``voxd``.

``ClientCatalogGateway`` maps each catalog verb onto the matching session-free
call on a :class:`VoxClientSync`. The client already parses the daemon's replies,
so this adapter holds no policy of its own; the daemon owns the catalog. It is a
structural match for :class:`~punt_vox.core.catalog_gateway.CatalogGateway` (no
inheritance), mirroring the playback-side
:class:`~punt_vox.client.gateway.ClientProgramGateway`.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.sync import VoxClientSync

if TYPE_CHECKING:
    from punt_vox.client.album_export import AlbumExport

__all__ = ["ClientCatalogGateway"]


@final
class ClientCatalogGateway:
    """Answer the ``CatalogGateway`` operations with WebSocket calls to ``voxd``."""

    __slots__ = ("_client",)
    _client: VoxClientSync

    def __new__(cls, client: VoxClientSync) -> Self:
        """Create a client catalog gateway."""
        self = super().__new__(cls)
        self._client = client
        return self

    def get(self, program: str, directory: str) -> AlbumExport:
        """Copy the album into *directory*, where ``~`` is the home directory.

        Raises:
            ValueError: If there is no home directory for the ``~`` or ``~user`` it
                starts with.
        """
        try:
            target = Path(directory).expanduser()
        except RuntimeError as exc:
            msg = f"there is no home directory for {directory!r}"
            raise ValueError(msg) from exc
        return self._client.music_get(program, target)

    def remove(self, program: str) -> None:
        """Delete the album, stopping its making and playing first."""
        self._client.music_remove(program)

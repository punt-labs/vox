"""Dispatch the saved-album verbs of the music tool: new, get, and remove.

Catalog operations share no running-program state with playback controls.
The gateway factory is called per invocation so endpoint changes take effect.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.mcp.music_args import MusicArgs

__all__ = ["CatalogVerbs"]


@final
class CatalogVerbs:
    """Author, export, and delete saved albums on behalf of the ``music`` tool."""

    __slots__ = ("_gateway_factory",)
    _gateway_factory: Callable[[], CatalogGateway]

    def __new__(cls, gateway_factory: Callable[[], CatalogGateway]) -> Self:
        """Create a catalog verbs."""
        self = super().__new__(cls)
        self._gateway_factory = gateway_factory
        return self

    def new(self, args: MusicArgs) -> str:
        """Create one verbatim-prompt track into a fresh catalog album."""
        if args.base_prompt is None:
            return MusicFault.rejecting("music new requires base_prompt")
        try:
            prompts = PromptSet.single(args.base_prompt)
            album_id = self._gateway_factory().new(prompts, args.canonical_title)
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps({"album_id": album_id})

    def get(self, args: MusicArgs) -> str:
        """Export a saved album into *dest*; return its locator and skipped parts."""
        if args.album_id is None or args.dest is None:
            return MusicFault.rejecting("music get requires album_id and dest")
        try:
            export = self._gateway_factory().get(args.album_id, args.dest)
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps(export.payload(args.album_id))

    def remove(self, args: MusicArgs) -> str:
        """Delete an album by id; if it is being made or playing, that stops first."""
        if args.album_id is None:
            return MusicFault.rejecting("music remove requires album_id")
        try:
            self._gateway_factory().remove(args.album_id)
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps({"removed": args.album_id})

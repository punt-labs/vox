"""The ``mic`` tools of one kind of program, one for each verb.

A kind is a value, :class:`Format`, and its label begins every tool name:
``music_create``, ``music_play`` and so on for the music kind. The verbs drive
the same two gateways as the ``vox music`` CLI, so both surfaces answer alike.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.usage import McpTool
from punt_vox.mcp.music_catalog import CatalogVerbs
from punt_vox.mcp.music_create import CreateVerb
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_replay import ReplayVerbs
from punt_vox.mcp.music_transport import TransportVerbs

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs import Format
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["ProgramTools"]


@final
class ProgramTools:
    """The verbs of one kind of program, and the tool name of each.

    The gateways and the preference register arrive as factories called on every
    use, so a caller that replaces one is honoured on the next call.
    """

    __slots__ = ("_kind", "_verbs")
    _kind: Format
    _verbs: tuple[tuple[str, Callable[..., str]], ...]

    def __new__(
        cls,
        kind: Format,
        program_factory: Callable[[], ProgramGateway],
        catalog_factory: Callable[[], CatalogGateway],
        pref_provider: Callable[[], MusicPreference],
    ) -> Self:
        """Create the verbs of *kind* over the two gateways."""
        self = super().__new__(cls)
        self._kind = kind
        marquee = MusicMarquee()
        create = CreateVerb(program_factory, pref_provider, marquee)
        replay = ReplayVerbs(program_factory, pref_provider, marquee)
        transport = TransportVerbs(kind, program_factory, marquee)
        catalog = CatalogVerbs(catalog_factory)
        self._verbs = (
            ("create", create.function(f"{kind.label}_create")),
            ("play", replay.play),
            ("pause", transport.pause),
            ("resume", transport.resume),
            ("stop", replay.stop),
            ("next", transport.advance),
            ("prev", transport.prev),
            ("back", transport.back),
            ("forward", transport.forward),
            ("shuffle", transport.shuffle),
            ("repeat", transport.repeat),
            ("speed", transport.speed),
            ("status", replay.status),
            ("list", replay.saved),
            ("show", replay.show),
            ("get", catalog.get),
            ("remove", catalog.remove),
        )
        return self

    def registrations(self) -> tuple[tuple[McpTool, Callable[..., str]], ...]:
        """Return each tool with the function that the server registers for it."""
        return tuple(
            (McpTool(f"{self._kind.label}_{verb}"), function)
            for verb, function in self._verbs
        )

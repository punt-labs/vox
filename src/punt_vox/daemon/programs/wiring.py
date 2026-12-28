"""The daemon's one seam to the Programs domain -- service plus wire handlers.

``ProgramSubsystem`` is the composition seam the daemon holds instead of reaching
into a dozen program modules: it builds the :class:`ProgramService` and its
:class:`Creations` from the on-disk store and the music producer, and hands
out the ``program_*`` and ``music_*`` wire handlers bound to that service.
Keeping the wiring here gives the daemon a single import into the subsystem
(PY-DP-10) and keeps the handler roster in exactly one place.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.output_health import OutputHealth
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.handler_set import ProgramHandlerSet
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.music_wiring import PlaylistMusic
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.sleeper import RealSleeper
from punt_vox.daemon.wire_text import SafeText

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.playback_engine import PlaybackEngine
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.types import MessageHandler

__all__ = ["ProgramSubsystem"]

# The commands that name or list saved albums. The transport and status commands
# are not here: they act on what already plays, and must not wait for a disk.
_ON_ALBUMS: Final = (
    "program_list",
    "program_on",
    "program_select",
    "music_manifest",
    "music_new",
    "music_remove",
)


@final
@dataclass(frozen=True, slots=True)
class LookFirst:
    """A handler that sees the folders of MP3s as they are when it is asked."""

    store: FilesystemProgramStore
    handler: MessageHandler

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Look at the folders on a worker thread, then handle the message."""
        await asyncio.to_thread(self.store.look)
        await self.handler(msg, websocket)


@final
class ProgramSubsystem:
    """Own the one ProgramService and expose its wire handlers to the daemon."""

    __slots__ = ("_library", "_output_health", "_service", "_store")
    _store: FilesystemProgramStore
    _output_health: OutputHealth
    _service: ProgramService
    _library: MusicLibrary

    def __new__(
        cls,
        root: Path,
        producer: Producer,
        engine: PlaybackEngine,
        settings: Callable[[], DaemonSettings],
    ) -> Self:
        """Create a program subsystem; ``settings`` is read as each creation starts."""
        self = super().__new__(cls)
        store = FilesystemProgramStore(root)
        self._store = store
        self._output_health = OutputHealth(root)
        sleeper = RealSleeper()
        creations = Creations(
            producer, sleeper, lambda: settings().parts_at_once, SafeText.scrub
        )
        self._service = ProgramService(creations, store, root, sleeper, engine)
        # The programs root may be synced across machines while the daemon
        # runs; the catalog finds a renamed, added or removed folder itself.
        self._service.catalog.follow(store)
        # Reading the tags of a large library takes seconds, so the daemon does
        # not wait for it to start; a command on albums waits, in LookFirst.
        store.look_soon()
        # The library shares the service's one catalog and store, so an authored
        # album is instantly listable/playable and a removed one vanishes.
        self._library = MusicLibrary(self._service.catalog, store, root, producer)
        return self

    @classmethod
    def production(cls, root: Path, engine: PlaybackEngine) -> Self:
        """Build the daemon's subsystem: the playlist producer, installed settings.

        The settings file is re-read as each creation starts, so a changed
        ``parts_at_once`` applies to the next ``music on`` without a restart.
        """
        return cls(
            root,
            PlaylistMusic.from_environment().producer(),
            engine,
            DaemonSettings.installed,
        )

    @property
    def service(self) -> ProgramService:
        """Return the service the daemon runs and the handlers drive."""
        return self._service

    @property
    def output_health(self) -> OutputHealth:
        """Return the output probe bound to the same root as the store."""
        return self._output_health

    @property
    def library(self) -> MusicLibrary:
        """Return the catalog-authoring seam (also the fetch music-part resolver)."""
        return self._library

    def handlers(self) -> dict[str, MessageHandler]:
        """Return the playback ``program_*`` and catalog ``music_*`` wire handlers."""
        routes = ProgramHandlerSet(self._service, self._library).routes()
        return routes | {n: LookFirst(self._store, routes[n]) for n in _ON_ALBUMS}

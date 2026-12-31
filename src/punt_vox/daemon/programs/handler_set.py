"""The ``program_*`` and ``music_*`` wire handlers, bound to one service and library."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.library_handlers import (
    MusicManifestHandler,
    MusicNewHandler,
    MusicRemoveHandler,
)
from punt_vox.daemon.programs.list_handler import ListHandler
from punt_vox.daemon.programs.on_handler import OnHandler
from punt_vox.daemon.programs.select_handler import SelectHandler
from punt_vox.daemon.programs.settings_handler import SettingsHandler
from punt_vox.daemon.programs.show_handler import ShowHandler
from punt_vox.daemon.programs.status_handler import StatusHandler
from punt_vox.daemon.programs.stop_handler import StopHandler
from punt_vox.daemon.programs.transport_handler import TransportHandler

if TYPE_CHECKING:
    from punt_vox.daemon.programs.library import MusicLibrary
    from punt_vox.daemon.programs.service import ProgramService
    from punt_vox.daemon.types import MessageHandler

__all__ = ["ProgramHandlerSet"]


@final
@dataclass(frozen=True, slots=True)
class ProgramHandlerSet:
    """The wire roster: playback verbs on the service, catalog verbs on the library.

    ``program_on`` is the one handler that reaches creation, and it goes through
    the service, which starts a creation and leaves playback alone.
    """

    service: ProgramService
    library: MusicLibrary

    def routes(self) -> dict[str, MessageHandler]:
        """Return every handler keyed by the wire type it answers."""
        service = self.service
        library = self.library
        reader = AlbumListReader()  # one scan at a time, whoever asks
        return {
            "program_on": OnHandler(service),
            "program_stop": StopHandler(service),
            **TransportHandler.handlers(service),
            "program_settings": SettingsHandler(service),
            "program_select": SelectHandler(service),
            "program_list": ListHandler(service, reader),
            "program_show": ShowHandler(service, library, reader),
            "program_status": StatusHandler(service, reader),
            "music_new": MusicNewHandler(library),
            "music_manifest": MusicManifestHandler(library),
            "music_remove": MusicRemoveHandler(
                library, service.release, service.creator.forget
            ),
        }

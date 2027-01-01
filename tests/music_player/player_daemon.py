"""The daemon behind the Music window, as the window's tests need it."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from _playback_doubles import UnusedPlaybackControls

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayerDaemon"]


@final
class PlayerDaemon(UnusedPlaybackControls):
    """A daemon that plays nothing until it is told to."""

    def __init__(self) -> None:
        self.changes = ChangeSignal()
        self._now = ProgramStatus.idle()
        self._albums: tuple[Album, ...] = ()

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self._now

    def catalog_albums(self) -> tuple[Album, ...]:
        return self._albums

    def play(self, album: Album, status: ProgramStatus) -> None:
        """Start playback, whose Playing tab only a whole scene can add."""
        self._albums, self._now = (album,), status
        self.changes.emit()

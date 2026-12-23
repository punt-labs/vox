"""Wire the voxd recording and fetch handlers to one shared store."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.paths import recordings_dir
from punt_vox.daemon.fetch_handler import FetchHandler
from punt_vox.daemon.play_handler import PlayHandler
from punt_vox.daemon.rec_handlers import RecRemoveHandler
from punt_vox.daemon.rec_list_handler import RecListHandler
from punt_vox.daemon.record_handler import RecordHandler
from punt_vox.daemon.record_store import RecordStore

if TYPE_CHECKING:
    from punt_vox.daemon.call_line import CallLine
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.programs.library import MusicLibrary
    from punt_vox.daemon.synthesis import SynthesisPipeline
    from punt_vox.daemon.types import MessageHandler
    from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

__all__ = ["RecordingHandlers"]


@final
class RecordingHandlers:
    """The recording and fetch routes of one daemon, over its subsystems.

    Every route built here shares one store, so the recording root and its
    path checks are the same whichever route a client reaches.
    """

    __slots__ = ("_call_line", "_defaults", "_library", "_playback", "_synthesis")
    _synthesis: SynthesisPipeline
    _playback: PlaybackQueue
    _library: MusicLibrary
    _call_line: CallLine
    _defaults: SpeechDefaults

    def __new__(
        cls,
        synthesis: SynthesisPipeline,
        playback: PlaybackQueue,
        library: MusicLibrary,
        call_line: CallLine,
        defaults: SpeechDefaults,
    ) -> Self:
        """Hold the subsystems the recording routes reach."""
        self = super().__new__(cls)
        self._defaults = defaults
        self._synthesis = synthesis
        self._playback = playback
        self._library = library
        self._call_line = call_line
        return self

    def handlers(self) -> dict[str, MessageHandler]:
        """Return the recording and fetch endpoints over one fresh store."""
        store = RecordStore(recordings_dir())
        return {
            "record": RecordHandler(
                synthesis=self._synthesis, store=store, defaults=self._defaults
            ),
            "play": PlayHandler(
                playback=self._playback, store=store, call_line=self._call_line
            ),
            "fetch": FetchHandler(store=store, music=self._library),
            "rec_list": RecListHandler(store),
            "rec_remove": RecRemoveHandler(store),
        }

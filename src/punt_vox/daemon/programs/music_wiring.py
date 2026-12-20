"""PlaylistMusic -- the production playlist producer, composed in one place.

This is part of the Programs composition root, beside ``ProgramSubsystem``
in ``wiring``: it is where the ElevenLabs provider, the loudness level, the
edge trim, and the length policy are bound together, so the music recipe
lives beside the Programs package that consumes it and no inner module has
to name a concrete provider. The levels check finishes its live tracks with
the same ``PlaylistMusic.finished`` recipe, so it measures what voxd plays.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, final

from punt_vox.core.provider_credentials import ProviderCredentials
from punt_vox.daemon.programs.edge_trim import EdgeTrim, EdgeTrimmedMusic
from punt_vox.daemon.programs.music_producer import LengthPolicy, MusicProducer
from punt_vox.daemon.programs.music_volume import MUSIC_VOLUME
from punt_vox.daemon.providers.elevenlabs_music import ElevenLabsMusicProvider

if TYPE_CHECKING:
    from punt_vox.core.types.provider_protocols import MusicProvider

__all__ = ["PlaylistMusic"]


@final
class PlaylistMusic:
    """Build the playlist ``MusicProducer`` voxd runs in production."""

    __slots__ = ()

    @staticmethod
    def finished(music: MusicProvider) -> MusicProvider:
        """Wrap ``music`` so each track is leveled, then trimmed as it is heard."""
        return EdgeTrimmedMusic(music, EdgeTrim(MUSIC_VOLUME.silence_floor_dbfs))

    @staticmethod
    def producer() -> MusicProducer:
        """Return ElevenLabs music, leveled and trimmed, at varied lengths.

        The key is read here, from the variable the readiness gate names, and
        passed explicitly. Boot calls this after the keys file is loaded and
        before any request runs, so the long-lived music client holds the
        daemon's own key -- never one a synthesis request has swapped into the
        environment for its own duration.
        """
        key_var = ProviderCredentials().api_key_env_vars()["elevenlabs"]
        music = ElevenLabsMusicProvider(api_key=os.environ.get(key_var))
        return MusicProducer(PlaylistMusic.finished(music), LengthPolicy())

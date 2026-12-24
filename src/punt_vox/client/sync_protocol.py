"""What a caller may ask of a synchronous voxd client, apart from which class it is."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path
    from typing import IO

    from punt_vox.client.album_export import AlbumExport
    from punt_vox.client.play_result import PlayResult
    from punt_vox.client.results import (
        CacheStatus,
        RecordingSummary,
        RecordResult,
        SynthesizeResult,
    )
    from punt_vox.core.types.health import HealthStatus
    from punt_vox.core.types.programs import PromptSet
    from punt_vox.core.types.provider_status_view import ProviderStatusView
    from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
    from punt_vox.core.types.session_view import SessionView, ViewRequest
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.types.voice_selection import VoiceSelection
    from punt_vox.core.voice_target import VoiceTarget

__all__ = ["SyncClient"]


class SyncClient(Protocol):
    """The calls a hook, command or tool makes of voxd, one connection per call.

    ``VoxClientSync`` is the one implementation. A consumer that only holds a
    client and calls it names this protocol, so it does not depend on the
    class that opens the connections.
    """

    def synthesize(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        once: int | None = None,
        timeout: float | None = None,
    ) -> SynthesizeResult:
        """Synthesize *text* and play it on the daemon host."""
        ...

    def chime(self, signal: str) -> PlayResult:
        """Play a bundled chime asset."""
        ...

    def record(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        name: str | None = None,
    ) -> RecordResult:
        """Synthesize into the daemon's recordings store."""
        ...

    def play(self, ref: str) -> PlayResult:
        """Play a stored recording on the daemon host."""
        ...

    def fetch(self, ref: str) -> bytes:
        """Return a stored recording's bytes."""
        ...

    def fetch_into(self, ref: str, sink: IO[bytes]) -> int:
        """Copy a recording into *sink* and return its verified size."""
        ...

    def voices(self, target: VoiceTarget) -> list[str]:
        """List the voices of *target*."""
        ...

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        """Change one of the daemon's provider, model or voice; return all three."""
        ...

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Change a repo's notify level, speak mode or vibe; return what was written."""
        ...

    def session_view(self, request: ViewRequest) -> SessionView:
        """Return the notify level, speak mode and vibe in force for *request*."""
        ...

    def vibe_nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count one prompt toward the vibe reminder; return where the count stands."""
        ...

    def health(
        self, *, timeout: float | None = None, output_dirs: bool = False
    ) -> HealthStatus:
        """Return the daemon's health snapshot."""
        ...

    def provider_status(
        self, provider: str | None = None, *, verify: bool = False
    ) -> ProviderStatusView:
        """Return the daemon's provider readiness."""
        ...

    def rec_list(self) -> tuple[RecordingSummary, ...]:
        """List the stored recordings."""
        ...

    def rec_remove(self, ref: str) -> None:
        """Remove a stored recording."""
        ...

    def cache_status(self) -> CacheStatus:
        """Return the daemon's cache status."""
        ...

    def cache_clear(self) -> int:
        """Clear the daemon's cache and return how many entries went."""
        ...

    def set_log_level(self, level: str) -> str:
        """Set the daemon's log level and return the one now in force."""
        ...

    def music_new(self, prompts: PromptSet, name: str | None = None) -> str:
        """Create one track into a fresh catalog album; return its album id."""
        ...

    def music_get(self, album_id: str, dest_dir: Path) -> AlbumExport:
        """Copy an album into *dest_dir*."""
        ...

    def music_remove(self, album_id: str) -> None:
        """Remove a saved album."""
        ...

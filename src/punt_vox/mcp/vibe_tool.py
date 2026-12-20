"""The ``vibe`` ``mic`` tool: set the session mood and expressive tags."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.mcp.vibe import VibeTool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.session_config import SessionConfig
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["VibeMcpTool"]


@final
class VibeMcpTool:
    """Apply one ``vibe`` call against the live session and program gateway.

    Holds call-time providers, so a test that replaces the server's module
    values is honoured on the next call; each call wires a fresh
    :class:`VibeTool` over them.
    """

    __slots__ = (
        "_config_dir_finder",
        "_gateway_provider",
        "_pref_provider",
        "_session_provider",
    )
    _session_provider: Callable[[], SessionConfig]
    _gateway_provider: Callable[[], ProgramGateway]
    _config_dir_finder: Callable[[], Path]
    _pref_provider: Callable[[], MusicPreference]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        gateway_provider: Callable[[], ProgramGateway],
        config_dir_finder: Callable[[], Path],
        pref_provider: Callable[[], MusicPreference],
    ) -> Self:
        """Create the vibe tool over its call-time providers."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._gateway_provider = gateway_provider
        self._config_dir_finder = config_dir_finder
        self._pref_provider = pref_provider
        return self

    def vibe(
        self,
        mood: str | None = None,
        tags: str | None = None,
        mode: str | None = None,
    ) -> str:
        """Set session mood and expressive tags.

        Controls how TTS voices sound during the session. Mood is a
        human-readable description; tags are ElevenLabs performance cues.

        Args:
            mood: Human-readable mood (e.g. "3am debugging", "excited").
                Stored as the ``vibe`` config field.
            tags: ElevenLabs expressive tags (e.g. "[tired] [slow]").
                Stored as ``vibe_tags``.
            mode: Vibe detection mode: "auto", "manual", or "off".
                In auto mode a prompt-time reminder nudges you to set the
                vibe from the conversation; manual uses the mood/tags you
                set here.

        Returns:
            JSON string with the updated vibe state. When music is playing, the
            reply also carries the music state and a ``music_hint`` directive telling
            you to make an album in the new mood and play it once a track is
            finished (see the ``/vibe`` skill).
        """
        tool = VibeTool(
            self._session_provider(),
            self._gateway_provider(),
            self._config_dir_finder,
            self._pref_provider(),
        )
        return tool.apply(mood, tags, mode)

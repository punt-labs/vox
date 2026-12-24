"""The ``vibe`` ``mic`` tool: set the session mood and expressive tags."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.vibe import VibeChange
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.vibe_command import MoodMusic, MusicPreference, VibeCommand

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.caller_settings import CallerSettings
    from punt_vox.mcp.vibe_ports import VibeSender

__all__ = ["VibeMcpTool"]


@final
class VibeMcpTool:
    """Apply one ``vibe`` call for the session making it.

    Holds call-time providers, so a test that replaces the server's module
    values is honoured on the next call; each call wires a fresh
    :class:`VibeCommand` over them. The *sender* is one object for the life of
    the server, because it holds the changes voxd has not taken yet.
    """

    __slots__ = ("_music", "_sender", "_settings")

    _settings: CallerSettings
    _sender: VibeSender
    _music: Callable[[], MoodMusic]

    def __new__(
        cls,
        settings: CallerSettings,
        sender: VibeSender,
        gateway: Callable[[], ProgramGateway],
        pref: Callable[[], MusicPreference],
    ) -> Self:
        """Create the vibe tool over the server's providers."""
        self = super().__new__(cls)
        self._settings = settings
        self._sender = sender
        self._music = lambda: MoodMusic(gateway(), pref())
        return self

    @staticmethod
    def preference() -> MusicPreference:
        """Return a fresh music preference tracing to the user's vibe-trace file."""
        return MusicPreference(VibeTraceLog.default())

    def vibe(
        self,
        mood: str | None = None,
        tags: str | None = None,
        mode: str | None = None,
    ) -> str:
        """Set session mood and expressive tags.

        Controls how TTS voices sound during this session; other sessions keep
        their own vibe. Mood is a human-readable description; tags are
        ElevenLabs performance cues.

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
            finished (see the ``/vibe`` skill). A ``warning`` says when voxd is down
            and the change is held for retry; an ``error`` says why it was refused.
        """
        change = VibeChange(mood=mood, tags=tags, mode=mode)
        session = self._settings.caller.require()
        command = VibeCommand(self._sender, self._settings.view, self._music())
        return command.apply(change, session)

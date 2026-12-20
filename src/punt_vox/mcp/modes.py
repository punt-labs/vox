"""The two mode tools: ``mic:notify`` and ``mic:speak``.

Each sets one session mode and persists it so hooks, which read the config
on their own, see the change.  Held apart from ``server.py`` so that module
stays under its size threshold; the tools are wired into ``mcp`` there.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.core.config import SpeakMode
from punt_vox.core.config_writer import ConfigWriter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.mcp.session_config import SessionConfig

__all__ = ["ModeTools"]


@final
class ModeTools:
    """Set the notification mode and the speak mode.

    Both write through :class:`ConfigWriter`, so a filesystem or config fault
    comes back as an ``{"error": ...}`` envelope, never as a raised tool
    error, and a notice the write raised rides the reply as ``warning``.
    """

    __slots__ = ("_config", "_session_provider")

    _config: ConfigWriter
    _session_provider: Callable[[], SessionConfig]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        config_dir_finder: Callable[[], Path],
    ) -> Self:
        """Create the mode tools over call-time session and directory providers."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._config = ConfigWriter(config_dir_finder)
        return self

    def notify(self, mode: Literal["y", "c"]) -> str:
        """Set notification mode.

        Whether notifications are chimes or TTS speech is controlled by the
        separate ``speak`` field (see the ``speak`` tool). Enabling initializes
        speak to "y" the first time; a later ``/mute`` or ``/unmute`` sticks.

        Route "off" through ``mic:enablement action="disable"`` -- disablement
        is the enablement channel, not a notify level (tool-enable-disable.md 2.3).
        Change the session voice through ``mic:voice`` -- notify is a mode toggle,
        not a voice-write channel.

        Args:
            mode: "y" (on) or "c" (continuous, adds real-time signals).

        Returns:
            JSON string with the updated config fields, plus a ``warning`` when
            the write landed but left something to fix, or an ``{"error": ...}``
            envelope when it could not be written.
        """
        session = self._session_provider()
        fault = self._config.refresh(session)
        if fault is not None:
            return fault
        updates: dict[str, str] = {"notify": mode}
        starts_speaking = ModeTools._starts_speaking(session)
        if starts_speaking:
            updates["speak"] = "y"

        # The session changes only once the files have: after an error reply
        # the two still agree.
        written = self._config.write_fields(updates)
        if written.error is None:
            ModeTools._adopt(session, mode, starts_speaking=starts_speaking)
        return written.reply({"notify": updates})

    @staticmethod
    def _starts_speaking(session: SessionConfig) -> bool:
        """Return whether enabling notifications should also turn speech on.

        "n" is the default sentinel: while speak is still at its default,
        enabling notifications starts in voice mode.
        """
        return session.speak == "n" and not session.speak_explicit

    @staticmethod
    def _adopt(
        session: SessionConfig, mode: Literal["y", "c"], *, starts_speaking: bool
    ) -> None:
        """Mirror a written notify mode, and the first speak default, in the session."""
        session.set_notify(mode)
        if starts_speaking:
            session.set_speak("y", explicit=False)

    def speak(self, mode: str) -> str:
        """Toggle spoken notifications on or off.

        Change the session voice through ``mic:voice`` -- speak is a mode
        toggle, not a voice-write channel.

        Args:
            mode: "y" for voice (TTS speech) or "n" for chimes only.

        Returns:
            JSON string with the updated fields, plus a ``warning`` when the
            write landed but left something to fix, or an ``{"error": ...}``
            envelope when the mode is invalid or could not be written.
        """
        session = self._session_provider()
        fault = self._config.refresh(session)
        if fault is not None:
            return fault
        if not SpeakMode.accepts(mode):
            return json.dumps({"error": f"Invalid mode '{mode}'. Use y/n."})
        written = self._config.write_fields({"speak": mode})
        if written.error is None:
            session.set_speak(mode)
        return written.reply({"speak": mode})

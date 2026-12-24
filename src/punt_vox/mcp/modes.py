"""The two mode tools: ``mic:notify`` and ``mic:speak``.

Thin clients of the daemon's ``session_settings`` RPC. Each sends one setting
with the session's repo root and shows what the daemon wrote: the daemon is the
only writer of these settings, so hooks, which read the config on their own,
see the change. Held apart from ``server.py`` so that module stays under its
size threshold; the tools are wired into ``mcp`` there.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.config import SpeakMode

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.types.session_settings import SettingsReply

__all__ = ["ModeTools"]


@final
class ModeTools:
    """Set the notification mode and the speak mode through the daemon.

    A refusal or a fault comes back as an ``{"error": ...}`` envelope, never as a
    raised tool error, and a notice the write raised rides the reply as
    ``warning``. The session is re-read from the settings only after the daemon
    wrote them, so after an error reply the session and the files still agree.
    """

    __slots__ = ("_exchange",)

    _exchange: SettingsExchange

    def __new__(
        cls,
        client_factory: Callable[[], SyncClient],
        on_written: Callable[[], object],
    ) -> Self:
        """Create the mode tools over a call-time client.

        *on_written* runs after the daemon wrote a setting, so the session
        re-reads what it wrote; after an error reply it does not run.
        """
        self = super().__new__(cls)
        self._exchange = SettingsExchange.over(client_factory, on_written)
        return self

    def notify(self, mode: Literal["y", "c"]) -> str:
        """Set notification mode.

        Whether notifications are chimes or TTS speech is controlled by the
        separate ``speak`` field (see the ``speak`` tool). This tool never writes
        speak: an unset mode behaves as voice, and ``/mute`` and ``/unmute``
        alone change it.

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
        reply = self._exchange.send("notify", mode)
        return json.dumps(ModeTools._body(reply, {"notify": reply.written()}))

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
        if not SpeakMode.accepts(mode):
            return json.dumps({"error": f"Invalid mode '{mode}'. Use y/n."})
        reply = self._exchange.send("speak", mode)
        return json.dumps(ModeTools._body(reply, reply.written()))

    @staticmethod
    def _body(reply: SettingsReply, written: Mapping[str, object]) -> dict[str, object]:
        """Return the tool reply: what was *written* or the refusal, plus any notice."""
        body: dict[str, object] = (
            {"error": reply.error} if reply.error is not None else dict(written)
        )
        if reply.warning is not None:
            body["warning"] = reply.warning
        return body

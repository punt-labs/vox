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

from punt_vox.core.types.session_settings import NotifyLevel, SpeakMode

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.client.settings_exchange import SettingsExchange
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

    def __new__(cls, exchange: SettingsExchange) -> Self:
        """Create the mode tools, sending through the server's one *exchange*."""
        self = super().__new__(cls)
        self._exchange = exchange
        return self

    def notify(self, mode: Literal["n", "y", "c"]) -> str:
        """Set Notify: when Vox notifies the user on its own.

        Off silences notifications only. Vox stays enabled and its other tools
        still work; ``mic:enablement action="disable"`` turns all of Vox off.

        Whether a notification is spoken or only chimes is the separate Voice
        setting (see the ``speak`` tool), which this tool never changes.
        ``mic:voice`` chooses who speaks.

        Args:
            mode: "n" (Off), "y" (On: task completion and permission prompts) or
                "c" (Continuous: also announces real-time signals).

        Returns:
            JSON string with the updated config fields and a ``message`` naming
            the setting as the user sees it, plus a ``warning`` when the write
            landed but left something to fix, or an ``{"error": ...}`` envelope
            when it could not be written.
        """
        reply = self._exchange.send("notify", mode)
        written = {"notify": reply.written()}
        return json.dumps(ModeTools._body(reply, written, NotifyLevel(mode).reply))

    def speak(self, mode: str) -> str:
        """Set Voice: whether notifications are spoken.

        Off still plays chimes. ``mic:notify`` decides when notifications
        happen, and ``mic:voice`` chooses who speaks.

        Args:
            mode: "y" (On: spoken) or "n" (Off: chimes only).

        Returns:
            JSON string with the updated fields and a ``message`` naming the
            setting as the user sees it, plus a ``warning`` when the write
            landed but left something to fix, or an ``{"error": ...}`` envelope
            when the mode is invalid or could not be written.
        """
        if not SpeakMode.accepts(mode):
            return json.dumps({"error": f"Invalid mode '{mode}'. Use y/n."})
        reply = self._exchange.send("speak", mode)
        return json.dumps(
            ModeTools._body(reply, reply.written(), SpeakMode(mode).reply)
        )

    @staticmethod
    def _body(
        reply: SettingsReply, written: Mapping[str, object], change: str
    ) -> dict[str, object]:
        """Return the *change* and what was *written*, or the refusal, with a notice."""
        body: dict[str, object] = (
            {"error": reply.error}
            if reply.error is not None
            else {**written, "message": f"♪ {change}"}
        )
        if reply.warning is not None:
            body["warning"] = reply.warning
        return body

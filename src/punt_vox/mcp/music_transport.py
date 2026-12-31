"""The music tools that move what plays or choose how it plays.

``music_next``, ``music_prev``, ``music_back``, ``music_forward``,
``music_pause`` and ``music_resume`` act on whatever is already playing;
``music_shuffle``, ``music_repeat`` and ``music_speed`` are saved settings that
work with nothing playing. None touches the catalog or the style register.

The verbs of each group differ only in the daemon call and the line to announce,
so each group has one render-and-report path and a new verb is a short method
here, not another copy of the try/except/render shape.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs import Format, SettingChange
    from punt_vox.core.types.programs.control import CommandOutcome
    from punt_vox.mcp.music_phrases import MusicMarquee

__all__ = ["TransportVerbs"]


@final
class TransportVerbs:
    """Move what plays, and choose how programs of one kind play.

    The gateway arrives as a factory called per invocation, so a caller that
    re-points the daemon connection between calls is honoured on the next one.
    """

    __slots__ = ("_gateway_factory", "_kind", "_marquee")
    _kind: Format
    _gateway_factory: Callable[[], ProgramGateway]
    _marquee: MusicMarquee

    def __new__(
        cls,
        kind: Format,
        gateway_factory: Callable[[], ProgramGateway],
        marquee: MusicMarquee,
    ) -> Self:
        """Create the verbs; the settings are the ones of programs of *kind*."""
        self = super().__new__(cls)
        self._kind = kind
        self._gateway_factory = gateway_factory
        self._marquee = marquee
        return self

    def advance(self) -> str:
        """Go to the next track; refused after the last one unless repeat is on.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().advance, self._marquee.skip())

    def prev(self) -> str:
        """Go to the previous track, or start this one again if there is none.

        With shuffle on, the previous track is the one heard before. On success
        add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().prev, "Previous.")

    def back(self) -> str:
        """Go back 10 seconds in the track, at most to its start.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().skip_back, "Back 10 seconds.")

    def forward(self) -> str:
        """Go forward 10 seconds in the track, at most to its end.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().skip_forward, "Forward 10 seconds.")

    def pause(self) -> str:
        """Pause the music and keep its place.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().pause, "Paused.")

    def resume(self) -> str:
        """Go on from where the music was paused.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        return self._run(self._gateway_factory().resume, "Resumed.")

    # None: the call only asks what the setting is.
    def shuffle(self, *, enabled: bool | None = None) -> str:
        """Play tracks in random order, or in the album's order.

        This is the user's saved choice for all music: change it only when the
        user asks, and say the new setting in one line. It works with nothing
        playing and never interrupts what plays.

        Args:
            enabled: True or false turns it on or off. Omit it to read it.

        Returns:
            JSON string: ``{"message", "shuffle", "repeat", "speed",
            "warning"}``. A ``warning`` that is not null says that the setting
            is not saved, or could not be read: tell the user.
        """
        return self._setting(
            "shuffle",
            None
            if enabled is None
            else lambda g: g.set_shuffle(self._kind, on=enabled),
        )

    # None: the call only asks what the setting is.
    def repeat(self, *, enabled: bool | None = None) -> str:
        """Start the album again after its last track, or stop there.

        This is the user's saved choice for all music: change it only when the
        user asks, and say the new setting in one line. It works with nothing
        playing and never interrupts what plays.

        Args:
            enabled: True or false turns it on or off. Omit it to read it.

        Returns:
            JSON string: ``{"message", "shuffle", "repeat", "speed",
            "warning"}``. A ``warning`` that is not null says that the setting
            is not saved, or could not be read: tell the user.
        """
        return self._setting(
            "repeat",
            None if enabled is None else lambda g: g.set_repeat(self._kind, on=enabled),
        )

    # None: the call only asks what the speed is.
    def speed(self, speed: float | None = None) -> str:
        """Play music faster at the same pitch.

        This is the user's saved choice for all music: change it only when the
        user asks, and say the new setting in one line. It works with nothing
        playing and never interrupts what plays.

        Args:
            speed: 1.0 to 1.5 in steps of 0.05. Omit it to read the speed.

        Returns:
            JSON string: ``{"message", "shuffle", "repeat", "speed",
            "warning"}``. A ``warning`` that is not null says that the setting
            is not saved, or could not be read: tell the user. Any other speed
            is an ``{"error": ...}`` envelope.
        """
        return self._setting(
            "speed",
            None if speed is None else lambda g: g.set_speed(self._kind, speed),
        )

    def _setting(
        self,
        name: str,
        # None when the call gave no value and only asks what the setting is.
        change: Callable[[ProgramGateway], SettingChange] | None,
    ) -> str:
        """Make a *change* to how music plays, or report the setting *name*."""
        ask = change or self._current
        try:
            done = ask(self._gateway_factory())
        except (ValueError, *DAEMON_ERRORS) as exc:  # no such speed, or a fault
            return MusicFault.of(exc)
        return json.dumps(
            {"message": f"♪ {done.settings.labels[name]}", **done.to_dict()}
        )

    def _current(self, gateway: ProgramGateway) -> SettingChange:
        """Return how programs of this kind play now, changing nothing."""
        return gateway.playback_settings(self._kind)

    def _run(self, op: Callable[[], CommandOutcome], phrase: str) -> str:
        """Run transport command *op* and render its outcome.

        A daemon fault funnels to the same JSON error envelope every other
        music tool answers with, so a client parses one failure shape.
        """
        try:
            outcome = op()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        return json.dumps(
            {"message": f"♪ {outcome.display(phrase)}", "applied": outcome.applied}
        )

"""The verbs of the ``music`` tool that move what plays or choose how it plays.

``next``, ``prev``, ``back``, ``forward``, ``pause`` and ``resume`` act on whatever
is already playing; ``shuffle``, ``repeat`` and ``speed`` are saved settings that
work with nothing playing. None touches the catalog or the style register.

The verbs of each group differ only in the daemon call and the line to announce,
so each group has one render-and-report path and a new verb is a short method
here, not another copy of the try/except/render shape.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs import Format
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs import SettingChange
    from punt_vox.core.types.programs.control import CommandOutcome
    from punt_vox.mcp.music_args import MusicArgs
    from punt_vox.mcp.music_phrases import MusicMarquee

__all__ = ["TransportVerbs"]


@final
class TransportVerbs:
    """Move what plays, and choose how it plays, for the ``music`` tool.

    The gateway arrives as a factory called per invocation, so a caller that
    re-points the daemon connection between calls is honoured on the next one.
    The marquee is shared with the dispatcher rather than rebuilt, so the whole
    tool speaks with one DJ voice.
    """

    __slots__ = ("_gateway_factory", "_marquee")
    _gateway_factory: Callable[[], ProgramGateway]
    _marquee: MusicMarquee

    def __new__(
        cls, gateway_factory: Callable[[], ProgramGateway], marquee: MusicMarquee
    ) -> Self:
        """Create a transport verbs."""
        self = super().__new__(cls)
        self._gateway_factory = gateway_factory
        self._marquee = marquee
        return self

    def advance(self) -> str:
        """Step the cursor to the next finished track."""
        return self._run(self._gateway_factory().advance, self._marquee.skip())

    def prev(self) -> str:
        """Go to the previous track, or start this one again if there is none.

        With shuffle on, the previous track is the one heard before.
        """
        return self._run(self._gateway_factory().prev, "Previous.")

    def back(self) -> str:
        """Go back 10 seconds in the track."""
        return self._run(self._gateway_factory().skip_back, "Back 10 seconds.")

    def forward(self) -> str:
        """Go forward 10 seconds in the track."""
        return self._run(self._gateway_factory().skip_forward, "Forward 10 seconds.")

    def pause(self) -> str:
        """Suspend the active source in place."""
        return self._run(self._gateway_factory().pause, "Paused.")

    def resume(self) -> str:
        """Continue a suspended source."""
        return self._run(self._gateway_factory().resume, "Resumed.")

    def shuffle(self, args: MusicArgs) -> str:
        """Turn shuffle on or off, or report it when the call says neither."""
        on = args.enabled
        return self._setting(
            "shuffle",
            None if on is None else lambda g: g.set_shuffle(Format.PLAYLIST, on=on),
        )

    def repeat(self, args: MusicArgs) -> str:
        """Turn repeat on or off, or report it when the call says neither."""
        on = args.enabled
        return self._setting(
            "repeat",
            None if on is None else lambda g: g.set_repeat(Format.PLAYLIST, on=on),
        )

    def speed(self, args: MusicArgs) -> str:
        """Change the speed, or report it when the call names none."""
        speed = args.speed
        return self._setting(
            "speed",
            None if speed is None else lambda g: g.set_speed(Format.PLAYLIST, speed),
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

    @staticmethod
    def _current(gateway: ProgramGateway) -> SettingChange:
        """Return how music plays now, changing nothing."""
        return gateway.playback_settings(Format.PLAYLIST)

    def _run(self, op: Callable[[], CommandOutcome], phrase: str) -> str:
        """Run transport command *op* and render its outcome.

        A daemon fault funnels to the same JSON error envelope every other
        ``music`` verb answers with, so a client parses one failure shape.
        """
        try:
            outcome = op()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        return json.dumps(
            {"message": f"♪ {outcome.display(phrase)}", "applied": outcome.applied}
        )

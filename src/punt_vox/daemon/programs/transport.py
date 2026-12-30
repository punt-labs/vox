"""``Transport`` -- the controls over what plays: start, stop, step, pause and skip.

It posts the commands that move the cursor to the single writer, and applies the ones
that leave the cursor alone at once, in place.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import Rotate, StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.suspension import PlaybackSuspension

if TYPE_CHECKING:
    from punt_vox.core.types.programs.format import Format
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.core.types.programs.playback_settings import (
        SettingChange,
        SettingsRequest,
    )
    from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
    from punt_vox.daemon.programs.control_channel import ControlChannel
    from punt_vox.daemon.programs.playback_choices import PlaybackChoices
    from punt_vox.daemon.programs.playback_source import Cue
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.selection import TrackChoice

__all__ = ["Transport"]


@final
class Transport:
    """Start, stop, step, pause and skip the one active source.

    Every control but :meth:`play` and :meth:`stop` returns ``False`` when nothing
    plays, or when a stop already posted will leave nothing playing.
    """

    __slots__ = ("_channel", "_choices", "_context", "_player", "_suspension")
    _channel: ControlChannel
    _choices: PlaybackChoices
    _context: ActiveContext
    _player: Player
    _suspension: PlaybackSuspension

    def __new__(
        cls,
        channel: ControlChannel,
        context: ActiveContext,
        player: Player,
        choices: PlaybackChoices,
    ) -> Self:
        """Create the controls of the source *channel* writes and *player* sounds."""
        self = super().__new__(cls)
        self._channel = channel
        self._choices = choices
        self._context = context
        self._player = player
        self._suspension = PlaybackSuspension(player)
        choices.on_speed_change(self._take_speed)
        return self

    @property
    def suspension(self) -> PlaybackSuspension:
        """Return the pause: the user's, and the one of a call."""
        return self._suspension

    @property
    def choices(self) -> PlaybackChoices:
        """Return how the user wants each kind of program played."""
        return self._choices

    @property
    def speed(self) -> float:
        """Return the speed of the program that plays; 1.0 when none does."""
        active = self._context.current
        return 1.0 if active is None else self._choices.of(active.kind).speed

    def change(self, request: SettingsRequest) -> SettingChange:
        """Make the changes *request* names; what plays goes on, at its new speed.

        Raises:
            ValueError: If the speed is not one a program can play at.
        """
        return self._choices.change(request)

    def _take_speed(self, kind: Format) -> None:
        """Go on at the new speed of *kind*, if a program of that kind plays."""
        active = self._context.current
        if active is not None and active.kind is kind:
            self._player.set_speed(self.speed)

    # A track of None starts at the first one.
    def play(self, active: ActiveSelection, track: TrackChoice | None) -> None:
        """Post the switch to ``active``, whose selection must hold a track.

        From idle it starts, and from a playing or paused source it displaces the
        active album and begins the new one. Resetting the user pause prevents the
        newly chosen album from inheriting the displaced one's; a call hold still
        applies.

        Raises:
            ValueError: If the selection has no such ``track``, or its audio file
                is missing. What plays is left alone.
        """
        start = None
        if track is not None:
            chosen = track.pick(active.selection.parts)
            location = self._context.location_of(chosen)
            if not (location.album_dir / location.file).is_file():
                msg = f"cannot play {track}: its audio file is missing"
                raise ValueError(msg)
            start = chosen.playable
        settings = partial(self._choices.of, active.kind)
        playback = SelectionPlayback(active.selection, start, settings)
        self._suspension.reset()
        self._channel.post(
            SwitchSelection(self._channel, self._context, playback, active)
        )

    def stop(self) -> None:
        """Post the stop that leaves nothing playing.

        Resetting the user pause first lets a stop from a paused source land idle
        exactly as from a playing one.
        """
        self._suspension.reset()
        self._channel.post(TurnOff(self._channel, self._context, IdlePlayback()))

    @property
    def will_play(self) -> bool:
        """Return whether something plays once every posted command has run."""
        return not self._channel.upcoming.is_off

    # A fault of None is a part that was played to its end.
    def end_part(self, cue: Cue, fault: PlaybackFault | None) -> None:
        """Post the move on from *cue*, whose part has ended or cannot play.

        When it was the last one, *fault* stays on show until the next play or stop.
        """
        off = TurnOff(self._channel, self._context, IdlePlayback(), fault)
        self._channel.post(Rotate(cue, self._suspension, off))

    def step_forward(self) -> bool:
        """Post the user's next, unless there is no track for it to go to."""
        if not self._channel.upcoming.has_next:
            return False
        return self._channel.post(StepForward())

    def step_back(self) -> bool:
        """Post the user's previous."""
        return self._channel.post(StepBack())

    def pause(self) -> bool:
        """Suspend the source in place."""
        return self._channel.apply_transport(self._suspension.pause)

    def resume(self) -> bool:
        """Continue a suspended source from where it stands."""
        return self._channel.apply_transport(self._suspension.resume)

    def skip(self, seconds: int) -> bool:
        """Move by *seconds* of the recording within the part, back if negative.

        Return False too when the player did not take it.
        """
        return not self._channel.source.is_off and self._player.skip(seconds)

"""The music tools that play saved albums and report on them.

``music_play`` and ``music_stop`` change what plays, and with it the genre that a
vibe hint names; ``music_status``, ``music_list`` and ``music_show`` only read.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.music_catalog_view import SavedAlbums
from punt_vox.core.music_state_view import MusicStateView
from punt_vox.core.types.programs.control import SelectionRequest, not_blank
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.music_phrases import MusicMarquee
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["ReplayVerbs"]


@final
class ReplayVerbs:
    """Play and stop saved albums, and report what plays and what is saved.

    The gateway and the preference register arrive as factories called per
    invocation, so a test that re-points either between calls is honoured on the
    next one.
    """

    __slots__ = ("_gateway_factory", "_marquee", "_pref_provider")
    _gateway_factory: Callable[[], ProgramGateway]
    _pref_provider: Callable[[], MusicPreference]
    _marquee: MusicMarquee

    def __new__(
        cls,
        gateway_factory: Callable[[], ProgramGateway],
        pref_provider: Callable[[], MusicPreference],
        marquee: MusicMarquee,
    ) -> Self:
        """Create the replay verbs."""
        self = super().__new__(cls)
        self._gateway_factory = gateway_factory
        self._pref_provider = pref_provider
        self._marquee = marquee
        return self

    def play(
        self,
        program: str | None = None,  # None: the last one played
        part: int | None = None,  # None: from the first track
    ) -> str:
        """Play a saved album, or the last one again; nothing is generated.

        Tracks play in the album's order and playback stops after the last one,
        unless repeat is on. A track finished later takes its place by itself.
        On success add no text: the audio panel is the whole response.

        Args:
            program: An id, a name, a style or a mood. The first of these that
                matches, in that order, decides; a style or a mood plays every
                album that has it. Omit it to play the last album again.
            part: The number of the finished track to start at, from 1, as
                ``music_show`` lists them. Omit it to start at the first.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope when nothing matches. With no ``program`` and nothing
            played yet, the error lists the saved albums to pick from.
        """
        try:
            request = SelectionRequest(program, part)
        except ValueError as exc:  # a blank program
            return MusicFault.of(exc)
        gateway = self._gateway_factory()
        try:
            outcome = gateway.select(request)
        except DAEMON_ERRORS as exc:  # nothing matches, or a fault
            if request.is_empty:
                return self._no_history(str(exc), gateway)
            return MusicFault.of(exc)
        self._pref_provider().confirm_selected(outcome, request.program)
        message = f"♪ {outcome.display(self._marquee.replay())}"
        return json.dumps({"message": message, "applied": outcome.applied})

    def stop(self) -> str:
        """Stop the music. An album that is being made carries on.

        On success add no text: the audio panel is the whole response.

        Returns:
            JSON string: ``{"message", "applied"}``, or an ``{"error": ...}``
            envelope on a daemon fault.
        """
        try:
            outcome = self._gateway_factory().stop()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        self._pref_provider().confirm_stopped(outcome)
        message = f"♪ {outcome.display(self._marquee.stopped())}"
        return json.dumps({"message": message, "applied": outcome.applied})

    def status(self) -> str:
        """Report what plays, the settings, and what is being made or went wrong.

        Returns:
            JSON string: ``{"message", "program", "music_mode"}``. The first
            line of ``message`` says what plays, the second the settings, and
            the rest name each album that is being made or that has failed,
            unmade or unrecorded tracks. A ``settings_warning`` in ``program``
            says that the settings are not saved: tell the user. A daemon fault
            is an ``{"error": ...}`` envelope.
        """
        try:
            report = self._gateway_factory().status()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        state = MusicStateView.of(report).to_dict()
        return json.dumps({"message": f"♪ {report.summary()}", **state})

    def saved(self) -> str:
        """List the saved albums, with their tags and their track counts.

        Returns:
            JSON string: ``{"message", "programs"}``. Each program carries its
            ``id``, whether it is ``making`` tracks now, and how many tracks are
            ``ready``, ``failed`` and ``unmade``, with the last reason. A daemon
            fault is an ``{"error": ...}`` envelope.
        """
        try:
            summaries = self._gateway_factory().catalog()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        albums = SavedAlbums.marked(summaries)
        return json.dumps({"message": albums.announced(), "programs": albums.to_wire()})

    def show(self, program: str) -> str:
        """Show the parts of one album, and which tracks failed and why.

        Args:
            program: The id or name of the album.

        Returns:
            JSON string: ``{"message", "program", "parts", "faults"}``. The
            ``part`` number of a part is the one that ``music_play`` takes. An
            unknown album is an ``{"error": ...}`` envelope.
        """
        try:
            view = self._gateway_factory().show(not_blank(program, "program"))
        except (ValueError, *DAEMON_ERRORS) as exc:
            return MusicFault.of(exc)
        return json.dumps({"message": f"♪ {view.display()}", **view.to_wire()})

    @staticmethod
    def _no_history(message: str, gateway: ProgramGateway) -> str:
        """Return the no-history reject with the saved-album list appended.

        A bare ``play`` over a fresh daemon has no album to repeat: the daemon's
        *message* says so, and the saved-album list gives the caller something to
        pick. The list is best-effort -- a second daemon fault (unreachable, not a
        missing history) drops it, so the caller still sees the original reject.
        """
        try:
            summaries = gateway.catalog()
        except DAEMON_ERRORS:
            return MusicFault.rejecting(message)
        return MusicFault.rejecting(SavedAlbums(summaries).appended_to(message))

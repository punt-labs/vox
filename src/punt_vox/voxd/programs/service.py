"""The ``ProgramService`` composition root -- the daemon's one playback seam.

``ProgramService`` owns the live orchestration: the single-writer
:class:`ControlChannel` over the active :class:`PlaybackSource`, the
:class:`ProgramLoop` and its player, the :class:`Catalog` built once from
``store.scan()``, the :class:`ActiveContext` that names which source plays, and
the :class:`AlbumCreator` that starts creations. Creation and playback meet only
in the catalog:
``create`` starts a creation and touches no playback state, and every playback
command plays the catalog's finished tracks and never starts, waits for, or
stops a creation.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.types_programs.status import ProgramStatus
from punt_vox.voxd.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.voxd.programs.album_creator import AlbumCreator
from punt_vox.voxd.programs.album_tags import TagQuery
from punt_vox.voxd.programs.catalog import Album, Catalog
from punt_vox.voxd.programs.change_signal import ChangeSignal
from punt_vox.voxd.programs.control_channel import ControlChannel
from punt_vox.voxd.programs.idle_playback import IdlePlayback
from punt_vox.voxd.programs.last_played import LastPlayed
from punt_vox.voxd.programs.lifecycle_signal import TurnOff
from punt_vox.voxd.programs.loop import ProgramLoop
from punt_vox.voxd.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.voxd.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.voxd.programs.nothing_to_play import NothingToPlay
from punt_vox.voxd.programs.playback_health import PlaybackHealth
from punt_vox.voxd.programs.playback_signal import StepBack, StepForward
from punt_vox.voxd.programs.rotate_policy import RotatePolicy
from punt_vox.voxd.programs.select_signal import SwitchSelection
from punt_vox.voxd.programs.selection import Selection
from punt_vox.voxd.programs.selection_playback import SelectionPlayback
from punt_vox.voxd.programs.status_projection import StatusProjection
from punt_vox.voxd.programs.suspension import PlaybackSuspension

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from punt_vox.types_programs.prompts import PromptSet
    from punt_vox.voxd.programs.album_id import AlbumId
    from punt_vox.voxd.programs.creation import Creations, CreationStart
    from punt_vox.voxd.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.voxd.programs.part import Part
    from punt_vox.voxd.programs.sleeper import Sleeper
    from punt_vox.voxd.programs.store import ProgramStore

__all__ = ["ProgramService"]

_RADIO_LABEL: Final = "radio"


@final
class ProgramService:
    """Own and drive the one active source; the handler-facing daemon seam."""

    __slots__ = (
        "_catalog",
        "_changes",
        "_channel",
        "_context",
        "_creator",
        "_health",
        "_last_played",
        "_loop",
        "_projection",
        "_root",
        "_supervisor",
        "_suspension",
    )
    _root: Path
    _catalog: Catalog
    _context: ActiveContext
    _channel: ControlChannel
    _creator: AlbumCreator
    _health: PlaybackHealth
    _loop: ProgramLoop
    _changes: ChangeSignal
    _suspension: PlaybackSuspension
    _supervisor: MpvSupervisor
    _last_played: LastPlayed
    _projection: StatusProjection

    def __new__(
        cls,
        creations: Creations,
        store: ProgramStore,
        root: Path,
        sleeper: Sleeper,
        mpv_socket: Path,
    ) -> Self:
        """Create a program service."""
        self = super().__new__(cls)
        self._root = root
        self._catalog = Catalog(store.scan())
        self._creator = AlbumCreator(self._catalog, store, creations)
        self._context = ActiveContext()
        self._channel = ControlChannel(IdlePlayback())
        self._health = PlaybackHealth()
        # The one persistent mpv process: the supervisor owns its lifecycle, the
        # derived player drives it, and the loop owns every loadfile. The service
        # resolves each Part's path via ``locate`` (it is the PlayerDirectory).
        self._supervisor = MpvSupervisor(mpv_socket, sleeper)
        player = MpvProgramPlayer(self._supervisor, self)
        # The suspension holds the effective pause and delegates click-free
        # pause/resume to the player; the service drives it and reports paused.
        self._suspension = PlaybackSuspension(player)
        self._loop = ProgramLoop(
            self._channel, player, sleeper, self._health, self._suspension
        )
        # One change signal drives the scene re-push: the single-writer fires it
        # after each applied command, the catalog after each new/remove.
        self._changes = ChangeSignal()
        self._channel.attach_change_signal(self._changes)
        self._catalog.attach_change_signal(self._changes)
        creations.attach_change_signal(self._changes)
        # A removed album takes its creation bookkeeping with it.
        self._changes.subscribe(self._creator)
        self._last_played = LastPlayed()
        self._projection = StatusProjection(
            self._channel, self._supervisor, self._health
        )
        return self

    @property
    def changes(self) -> ChangeSignal:
        """Return the change signal the music player subscribes to (PY-DP-8)."""
        return self._changes

    # -- injected seam (PlayerDirectory) -------------------------------------

    def locate(self, part: Part) -> Path:
        """Return the on-disk path of ``part`` for the active source (the player)."""
        return self._context.locate(part)

    # -- daemon lifecycle --------------------------------------------------

    async def serve_control(self) -> None:
        """Run the sole control-channel writer for the daemon's lifetime."""
        await self._channel.serve()

    async def run_playback(self) -> None:
        """Run the playback loop for the daemon's lifetime."""
        await self._loop.run()

    async def run_player_supervisor(self) -> None:
        """Run the mpv supervisor for the daemon's lifetime (spawn/connect/restart).

        Cancelling this task on shutdown drives the supervisor's graceful teardown
        (quit then hard-kill), so the one mpv process leaves no orphan.
        """
        await self._supervisor.run()

    async def run_once(self) -> None:
        """Apply exactly one queued command -- the test seam for the writer."""
        await self._channel.apply_next()

    def shutdown(self) -> None:
        """Tear down live work on daemon stop: cancel the running creations.

        The daemon stopping is the one thing that ends a creation early. The
        one mpv process is torn down by cancelling the supervisor task (its
        ``run`` finally quits then kills mpv), so this only stops creation.
        """
        self._creator.shutdown()

    # -- observation (authoritative, read per call, never cached) ----------

    def status(self, *, user_pause_only: bool = False) -> ProgramStatus:
        """Return the daemon's authoritative playback status, read fresh per call.

        The pause flag normally includes an active call hold. The music panel
        opts into just the user pause so its toggle remains an intent control.
        """
        active = self._context.current
        if active is None:
            return ProgramStatus.idle()
        base = self._projection.of(active)
        paused = (
            self._suspension.user_paused
            if user_pause_only
            else self._suspension.is_paused
        )
        return replace(base, paused=base.now_playing is not None and paused)

    def catalog_albums(self) -> tuple[Album, ...]:
        """Return every catalog album, newest first (the ``list`` view)."""
        return self._catalog.by_tags(TagQuery())

    @property
    def catalog(self) -> Catalog:
        """Return the one catalog creation writes and playback reads."""
        return self._catalog

    def active_backing_locators(self) -> frozenset[str]:
        """Return the album locators ``remove`` must refuse.

        An album a creation is writing into is protected, so removing it cannot
        pull the directory out from under a track being made; so is every album
        the playing selection spans.
        """
        playing = self._channel.source
        spanned: frozenset[str] = (
            playing.selection.locators
            if isinstance(playing, SelectionPlayback) and not playing.is_off
            else frozenset()
        )
        return spanned | self._creator.locators()

    def held(self, locator: str) -> int:
        """Return how many of the album's tracks creations are making now."""
        return self._creator.held(locator)

    def unmade(self, locator: str) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        return self._creator.unmade(locator)

    def unrecorded(self, locator: str) -> tuple[UnrecordedTrack, ...]:
        """Return the album's tracks whose outcome could not be written."""
        return self._creator.unrecorded(locator)

    # -- creation (never touches playback) ---------------------------------

    def create(
        self,
        *,
        style: str | None,
        vibe: str | None,
        name: str | None,
        prompts: PromptSet | None,
    ) -> CreationStart:
        """Bind or mint the album and start making its missing tracks.

        Returns the indices being made, or why there are none, at once: no
        track is waited for.
        Nothing that plays is stopped, switched or started -- the agent plays
        the album once a track is finished. :class:`AlbumCreator` holds the
        resume-or-mint rules.

        Raises:
            ValueError: If no prompts were given (vox writes no music prompt),
                or the daemon settings hold an invalid value.
            OSError: If the daemon settings file cannot be read.
        """
        return self._creator.create(style=style, vibe=vibe, name=name, prompts=prompts)

    # -- playback (never touches creation) ---------------------------------

    def replay(self, query: TagQuery) -> None:
        """Play the union Selection of every album matching ``query``.

        Raises:
            ValueError: If no album matches, or albums match but none has a
                finished track -- the two are told apart.
        """
        selection = self._catalog.select(query)
        if not selection:
            raise ValueError(
                selection.read_fault()
                or NothingToPlay.for_query(self._catalog.by_tags(query))
            )
        self._start_replay(selection, _RADIO_LABEL)

    # None is the bare ``play``: replay the album played last.
    def replay_album(self, album_id: AlbumId | None) -> None:
        """Replay a single album resolved by its id, or the last one played.

        With no id this is the no-argument ``play`` path: it repeats the album
        last recorded here, so a bare ``play`` never silently falls back to an
        arbitrary album -- with no history the register raises and the surface
        lists the catalog instead. Distinguishes an unknown id from a
        known-but-empty album, and an empty album a creation is filling from
        one nothing will fill.

        Raises:
            ValueError: If there is no last-played album, or the album is
                missing or contains no playable parts.
        """
        if album_id is None:
            album_id = self._last_played.require()
        album = self._catalog.by_id(album_id)
        if album is None:
            msg = f"no album with id {album_id.value!r}"
            raise ValueError(msg)
        selection = Selection.live([album])
        if not selection:
            being_made = album.locator in self._creator.locators()
            raise ValueError(
                selection.read_fault()
                or NothingToPlay.for_album(album_id, being_made=being_made)
            )
        self._last_played.remember(album_id)
        self._start_replay(selection, album.locator)

    def advance(self) -> bool:
        """User transport next: step the cursor forward, stalling at the last part.

        Distinct from the loop's end-of-part advance (its own ``Rotate``), which
        wraps. Return False if the queue tail is off.
        """
        return self._channel.post(StepForward())

    def prev(self) -> bool:
        """User transport prev: step a replay cursor back, floored at the first part.

        Return False if the queue tail is off.
        """
        return self._channel.post(StepBack())

    def pause(self) -> bool:
        """Suspend the active source in place, or return False when off."""
        return self._channel.apply_transport(self._suspension.pause)

    def resume(self) -> bool:
        """Continue a suspended source, or return False when off."""
        return self._channel.apply_transport(self._suspension.resume)

    @contextmanager
    def hold_music_for_call(self) -> Generator[None]:
        """Suspend music while a call runs, independently of transport controls."""
        try:
            with self._suspension.hold_for_call():
                self._changes.emit()
                yield
        finally:
            self._changes.emit()

    def stop(self) -> None:
        """Stop playback and go idle; a creation writing an album carries on.

        Resetting the user pause first lets ``stop`` from a paused source land
        idle exactly as from a playing one.
        """
        self._suspension.reset()
        self._channel.post(TurnOff(self._channel, self._context, IdlePlayback()))

    # -- internals ---------------------------------------------------------

    def _start_replay(self, selection: Selection, label: str) -> None:
        """Seed a replay over ``selection`` and post the switch, rejecting empty.

        A switch is start-or-switch (Z Fork A, SWITCH): from idle it starts, and
        from a playing *or* paused source it displaces the active album and begins
        the new one at part 1. Resetting the user pause prevents the newly chosen
        album from inheriting the displaced one's pause; a call hold still applies.
        Both callers have already refused an empty ``selection``.
        """
        playback = SelectionPlayback(selection, RotatePolicy())
        active = ActiveSelection(self._root, selection, label)
        self._suspension.reset()
        self._channel.post(
            SwitchSelection(self._channel, self._context, playback, active)
        )

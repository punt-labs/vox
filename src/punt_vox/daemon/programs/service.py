"""The ``ProgramService`` composition root -- the daemon's one playback seam.

``ProgramService`` owns the live orchestration: the single-writer
:class:`ControlChannel` over the active :class:`PlaybackSource`, the
:class:`ProgramLoop` and its player, the :class:`Catalog` built once from
``store.scan()``, the :class:`ActiveContext` that names which source plays, and
the :class:`AlbumCreator` that starts creations. Creation and playback meet only
in the catalog:
``create`` starts a creation and touches no playback state, and every playback
command plays the catalog's finished tracks and never starts, waits for, or
stops a creation. Only ``release``, which readies an album for removal, ends both.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.album_creator import AlbumCreator
from punt_vox.daemon.programs.catalog import Album, Catalog
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.last_played import LastPlayed
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.loop import ProgramLoop
from punt_vox.daemon.programs.nothing_to_play import (
    AlbumNotPlayableError,
    NothingToPlay,
    PlayRefusal,
)
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.playback_health import PlaybackHealth
from punt_vox.daemon.programs.playback_signal import StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.selection import SelectedPart, Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.status_projection import StatusProjection
from punt_vox.daemon.programs.suspension import PlaybackSuspension

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Generator
    from pathlib import Path

    from punt_vox.core.types.programs.control import StartRequest
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.album_tags import TagQuery
    from punt_vox.daemon.programs.creation import Creations, CreationStart
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_engine import PlaybackEngine
    from punt_vox.daemon.programs.playback_source import PlaybackSource
    from punt_vox.daemon.programs.selection import TrackChoice
    from punt_vox.daemon.programs.sleeper import Sleeper
    from punt_vox.daemon.programs.store import ProgramStore

__all__ = ["ProgramService"]

_RADIO_LABEL: Final = "radio"
_RADIO_TITLE: Final = "Several albums"


@final
class ProgramService:
    """Own and drive the one active source; the handler-facing daemon seam."""

    __slots__ = (
        "_catalog",
        "_changes",
        "_channel",
        "_context",
        "_creator",
        "_engine",
        "_health",
        "_last_played",
        "_loop",
        "_projection",
        "_root",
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
    _engine: PlaybackEngine
    _last_played: LastPlayed
    _projection: StatusProjection

    def __new__(
        cls,
        creations: Creations,
        store: ProgramStore,
        root: Path,
        sleeper: Sleeper,
        engine: PlaybackEngine,
    ) -> Self:
        """Create a program service that plays through *engine*."""
        self = super().__new__(cls)
        self._root = root
        self._catalog = Catalog(store.scan())
        self._creator = AlbumCreator(self._catalog, store, creations)
        self._context = ActiveContext()
        self._channel = ControlChannel(IdlePlayback())
        self._health = PlaybackHealth()
        # The engine's player drives its process, and the loop owns every load.
        # The service resolves each Part's path via ``locate`` (it is the
        # PlayerDirectory).
        self._engine = engine
        player = engine.player(self)
        # The suspension holds the effective pause and delegates click-free
        # pause/resume to the player; the service drives it and reports paused.
        self._suspension = PlaybackSuspension(player)
        self._loop = ProgramLoop(
            self._channel, player, sleeper, self._health, self._suspension
        )
        # One change signal drives the scene re-push: the single-writer fires it
        # after each applied command, the catalog after each new/remove, and the
        # engine and the loop's health when a playback fault comes or goes.
        self._changes = ChangeSignal()
        for source in (self._channel, self._catalog, creations, engine, self._health):
            source.attach_change_signal(self._changes)
        self._last_played = LastPlayed()
        self._projection = StatusProjection(self._channel, self._engine, self._health)
        return self

    @property
    def changes(self) -> ChangeSignal:
        """Return the change signal the music player subscribes to (PY-DP-8)."""
        return self._changes

    # -- injected seam (PlayerDirectory) -------------------------------------

    def locate(self, part: Part) -> PartLocation:
        """Return the album folder and the file name of ``part``.

        The file name comes from the manifest and is not trusted: the player
        checks that it is a regular file inside the folder before it loads it.
        """
        selected = self._context.find(part)
        return PartLocation(self._root / selected.locator, selected.part.identity)

    # -- daemon lifecycle --------------------------------------------------

    def lifetime_jobs(
        self,
    ) -> tuple[Callable[[], Coroutine[object, object, None]], ...]:
        """Return the coroutine functions the daemon runs for its whole lifetime.

        In start order: the sole control-channel writer, the mpv supervisor
        (spawn, connect, restart; cancelling it on shutdown drives its graceful
        teardown, quit then hard-kill, so the one mpv leaves no orphan), and
        the playback loop, which waits on the supervisor before any load.
        """
        return (self._channel.serve, self._engine.run, self._loop.run)

    async def run_once(self) -> None:
        """Apply exactly one queued command -- the test seam for the writer."""
        await self._channel.apply_next()

    def begin_stop(self) -> None:
        """Tell the engine the daemon is stopping, before open requests finish."""
        self._engine.begin_stop()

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
        has_part = base.now_playing is not None or base.unlisted
        return replace(
            base,
            paused=has_part and paused,
            call_held=has_part and self._suspension.call_held,
        )

    def catalog_albums(self) -> tuple[Album, ...]:
        """Return every catalog album, newest first (the ``list`` view)."""
        return self._catalog.albums()

    @property
    def catalog(self) -> Catalog:
        """Return the one catalog creation writes and playback reads."""
        return self._catalog

    @property
    def creator(self) -> AlbumCreator:
        """Return the creator, which knows what each album still lacks."""
        return self._creator

    # -- creation (never touches playback) ---------------------------------

    def create(self, request: StartRequest) -> CreationStart:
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
        return self._creator.create(request)

    # -- playback (never touches creation) ---------------------------------

    # A track of None starts at the first one, here and in ``replay_album``.
    def replay(self, query: TagQuery, track: TrackChoice | None = None) -> None:
        """Play the union Selection of every album matching ``query``.

        Raises:
            ValueError: If no album matches, or albums match but none has a
                finished track -- the two are told apart -- or ``track`` cannot
                be played.
        """
        selection = self._catalog.select(query)
        if not selection:
            raise ValueError(
                selection.read_fault()
                or NothingToPlay.for_query(self._catalog.by_tags(query))
            )
        active = ActiveSelection(selection, _RADIO_LABEL, _RADIO_TITLE)
        self._switch_to(active, selection, track)

    # An album_id of None is the bare ``play``: replay the album played last.
    def replay_album(
        self, album_id: AlbumId | None, track: TrackChoice | None = None
    ) -> Album:
        """Replay a single album resolved by its id, or the last one played.

        It starts at ``track``, from the beginning of it, whatever plays or is
        paused, and goes on in order from there.

        With no id this is the no-argument ``play`` path: it repeats the album
        last recorded here, so a bare ``play`` never silently falls back to an
        arbitrary album -- with no history the register raises and the surface
        lists the catalog instead. Distinguishes an unknown id from a
        known-but-empty album, and an empty album a creation is filling from
        one nothing will fill.

        Returns the album now playing, so a caller that passed no id can say
        which one that is.

        Raises:
            AlbumNotPlayableError: If the album is missing or contains no
                playable parts, or ``track`` cannot be played; its reason tells
                the cases apart. What plays is left alone.
            ValueError: If there is no last-played album.
        """
        if album_id is None:
            album_id = self._last_played.require()
        album = self._catalog.by_id(album_id)
        if album is None:
            raise AlbumNotPlayableError(album_id, PlayRefusal.MISSING)
        selection = Selection.live([album])
        if not selection:
            being_made = album.id in self._creator.making()
            raise NothingToPlay.for_album(album, selection, being_made=being_made)
        title = album.manifest.tags.display_title()
        active = ActiveSelection(selection, album.locator, title)
        try:
            self._switch_to(active, selection, track)
        except ValueError as exc:
            reason = PlayRefusal.NO_TRACK
            raise AlbumNotPlayableError(album_id, reason, str(exc)) from exc
        self._last_played.remember(album_id)
        return album

    def advance(self) -> bool:
        """User transport next: step the cursor forward, stalling at the last part.

        Distinct from the loop's end-of-part advance (its own ``Rotate``), which
        wraps. Return False if the queue tail is off.
        """
        return self._channel.post(StepForward())

    def prev(self) -> bool:
        """User transport prev: step the cursor back, or start the first part again.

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

    # -- removal -----------------------------------------------------------

    async def release(self, album: Album) -> None:
        """Stop making and playing ``album``, so its folder can be deleted.

        Playback stops when a track of this album is the one playing or paused,
        or is what a ``play`` still waiting to be applied will start. When a
        waiting ``play`` of another album ends this one, it is only waited for.
        Nothing is awaited after the last look at playback and creation, so a
        caller that deletes the album at once leaves no moment for it to be
        played or made again.
        """
        await self._creator.cancel(album.id)
        while self._plays(album, self._channel.source) or self._plays(
            album, self._channel.upcoming
        ):
            if self._plays(album, self._channel.upcoming):
                self.stop()
            await self._channel.join()
            await self._creator.cancel(album.id)
        self._last_played.forget(album.id)

    # -- internals ---------------------------------------------------------

    @staticmethod
    def _plays(album: Album, source: PlaybackSource) -> bool:
        """Return whether ``source`` is on a track of ``album``."""
        cue = source.cue
        return cue is not None and SelectedPart.album_of(cue.part) == album.id.value

    def _switch_to(
        self, active: ActiveSelection, selection: Selection, track: TrackChoice | None
    ) -> None:
        """Post the switch to ``selection``, whose parts ``active`` finds.

        A switch is start-or-switch (Z Fork A, SWITCH): from idle it starts, and
        from a playing *or* paused source it displaces the active album and begins
        the new one. Resetting the user pause prevents the newly chosen
        album from inheriting the displaced one's pause; a call hold still applies.
        Both callers have already refused an empty selection.

        Raises:
            ValueError: If the selection has no such ``track``, or its audio file
                is missing. What plays is left alone.
        """
        start = None
        if track is not None:
            chosen = track.pick(selection.parts)
            if not (self._root / chosen.locator / chosen.part.identity).is_file():
                msg = f"cannot play {track}: its audio file is missing"
                raise ValueError(msg)
            start = chosen.playable
        playback = SelectionPlayback(selection, start)
        self._suspension.reset()
        self._channel.post(
            SwitchSelection(self._channel, self._context, playback, active)
        )

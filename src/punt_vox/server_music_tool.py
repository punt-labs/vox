"""The single ``music`` ``mic`` tool: one subcommand-dispatched playback+catalog verb.

``vox <group> <subcommand>`` maps to the MCP tool ``<group>`` with its first
argument ``<subcommand>``; ``music`` is the reference. One :class:`MusicTool`
collapses what were seven tools (``music``/``music_play``/``music_list``/
``music_next`` plus the ``music_new``/``get``/``remove`` catalog verbs) behind a
``subcommand`` argument, routed through an explicit method table -- polymorphism
over an ``if``-ladder (PY-OO-6). Playback verbs drive the :class:`ProgramGateway`
seam; catalog verbs drive the :class:`CatalogGateway` seam, the same two seams
the ``vox music`` CLI hits, so both surfaces share one code path.

Held apart from ``server.py`` so that module stays under the module-size and
class-count thresholds, mirroring how ``server_audio_tools.py`` was split out.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, ClassVar, Literal, Self, final

from punt_vox.music_args import MusicArgs
from punt_vox.music_faults import DAEMON_ERRORS, MusicFault
from punt_vox.music_phrases import MusicMarquee
from punt_vox.music_state_view import MusicStateView
from punt_vox.server_music_catalog import CatalogVerbs
from punt_vox.server_music_replay import ReplayVerbs
from punt_vox.server_music_transport import TransportVerbs
from punt_vox.types_programs.control import StartRequest
from punt_vox.types_programs.prompts import PromptSet

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.catalog_gateway import CatalogGateway
    from punt_vox.music_session import MusicSession
    from punt_vox.program_gateway import ProgramGateway
    from punt_vox.vibe_command import MusicPreference

__all__ = ["MusicSubcommand", "MusicTool"]

MusicSubcommand = Literal[
    "on",
    "stop",
    "play",
    "next",
    "prev",
    "pause",
    "resume",
    "new",
    "list",
    "status",
    "get",
    "remove",
]


@final
class MusicTool:
    """Dispatch one ``music`` subcommand to its playback or catalog handler.

    Holds the two gateway seams (playback + catalog) and the session/preference
    registers as call-time providers, so a test that patches the server's
    module globals is honoured on the next call. The DJ-booth marquee is owned
    outright. The subcommand selects a handler through :data:`_HANDLERS`, an
    explicit method map -- never ``getattr``-by-name (PY-TS-11).
    """

    __slots__ = (
        "_catalog",
        "_marquee",
        "_pref_provider",
        "_program_factory",
        "_replay",
        "_session_provider",
        "_transport",
    )
    _program_factory: Callable[[], ProgramGateway]
    _catalog: CatalogVerbs
    _transport: TransportVerbs
    _replay: ReplayVerbs
    _session_provider: Callable[[], MusicSession]
    _pref_provider: Callable[[], MusicPreference]
    _marquee: MusicMarquee

    def __new__(
        cls,
        program_factory: Callable[[], ProgramGateway],
        catalog_factory: Callable[[], CatalogGateway],
        session_provider: Callable[[], MusicSession],
        pref_provider: Callable[[], MusicPreference],
    ) -> Self:
        """Create a music tool."""
        self = super().__new__(cls)
        self._program_factory = program_factory
        self._catalog = CatalogVerbs(catalog_factory)
        self._session_provider = session_provider
        self._pref_provider = pref_provider
        self._marquee = MusicMarquee()
        self._transport = TransportVerbs(program_factory, self._marquee)
        self._replay = ReplayVerbs(program_factory, pref_provider, self._marquee)
        return self

    def dispatch(
        self,
        subcommand: MusicSubcommand,
        style: str | None = None,
        vibe: str | None = None,
        name: str | None = None,
        title: str | None = None,
        album_id: str | None = None,
        base_prompt: str | None = None,
        variations: list[str] | None = None,
        dest: str | None = None,
    ) -> str:
        """Route one ``music`` call to its subcommand handler.

        Making and playing are separate. ``on`` starts a creation of an
        album's tracks and returns at once; it plays nothing, so tell the user
        the album is being made. Once ``list`` shows a finished track in that
        album, call ``play`` with its ``album_id``; tracks finished later join
        playback by themselves. ``status`` reports playback only; failed
        tracks, which are never made again, show in ``list``.

        vox never interprets a genre -- YOU, the calling agent, author the
        prompts. On ``on`` (and on any style/vibe change) supply ``base_prompt``
        plus exactly 12 literal, genre-accurate ``variations`` (one per track);
        voxd makes track ``i`` from ``base_prompt`` + ``variations[i]``.
        Always write them: follow the ``music-create`` skill, which holds the
        authoring rules and one template per genre. Without the skill, two
        rules still hold: vary within the genre (form, tempo, mode, lead
        instrument, mood), never drifting to genre-alien instruments; and
        never name an artist, band, composer or copyrighted work -- ElevenLabs
        rejects those with ``bad_prompt``, so describe the music itself.

        Args:
            subcommand: The verb -- ``on`` makes an album; ``play``/``stop``/
                ``next``/``prev``/``pause``/``resume`` drive playback;
                ``new``/``get``/``remove`` mutate the saved catalog; ``list``
                shows it and ``status`` reports what is playing.
            style: Style tag the album ``on`` makes is filed under, and the
                tag radio ``play`` selects by.
            vibe: Vibe tag radio for ``play``.
            name: Existing album handle ``play`` replays by name.
            title: Human album title the authoring verbs (``on``/``new``)
                give the album they create; it becomes the album's unique
                ``name`` and rides the ID3 ``TALB``/``TIT2`` frames.
            album_id: Bare album id for ``play``/``get``/``remove``.
            base_prompt: Authored base for ``on`` (with the 12 ``variations``)
                and the verbatim single prompt for ``new``.
            variations: The 12 ``on`` track variations; requires ``base_prompt``.
            dest: Destination directory ``get`` exports the album into.

        Returns:
            JSON string: ``{"message", "applied", "started"}`` for ``on`` --
            ``started`` lists the tracks being made, ``album`` and
            ``album_id`` name the album they go into (the id is what ``play``
            takes), and an empty ``started`` comes with ``applied`` false and
            a "no tracks to make" message saying why;
            ``{"message", "applied"}`` for the playback verbs (``play``
            adds a ``warning`` when its genre lookup failed and no vibe hint
            will follow); ``{"message", "programs"}`` for ``list``, each album carrying
            ``making`` and the ``unmade`` track count;
            ``{"message", "program", "music_mode"}`` for ``status``;
            ``{"album_id"}``/``{"album_id", "path"}``/``{"removed"}`` for the
            catalog verbs; and an ``{"error": ...}`` envelope on a daemon fault
            or malformed prompt. The playback verbs emit no agent prose; ``on``
            is reported to the user, because it plays nothing.
        """
        self._session_provider().refresh_from_config()
        args = MusicArgs(
            subcommand=subcommand,
            style=style,
            vibe=vibe,
            name=name,
            title=title,
            album_id=album_id,
            base_prompt=base_prompt,
            variations=variations,
            dest=dest,
        )
        if (handler := self._HANDLERS.get(subcommand)) is None:
            return MusicFault.rejecting(f"unknown music subcommand: {subcommand!r}")
        return handler(self, args)

    def _on(self, args: MusicArgs) -> str:
        """Start a creation of the album's tracks from the authored prompts.

        Returns at once with the tracks started, or the reason there are
        none. Nothing plays: ``play`` the album once a track is finished.
        """
        session = self._session_provider()
        style = args.canonical_style
        try:
            prompts = PromptSet.from_tool_args(args.base_prompt, args.variations)
            outcome = self._program_factory().start(
                StartRequest(
                    style=style,
                    vibe=session.vibe,
                    name=args.canonical_title,
                    prompts=prompts,
                )
            )
            self._pref_provider().confirm_started(outcome, style, session.vibe)
            message = f"♪ {outcome.display(self._marquee.generating(style))}"
        except (ValueError, *DAEMON_ERRORS) as exc:  # malformed prompt or fault
            return MusicFault.of(exc)
        return json.dumps({**outcome.to_dict(), "message": message})

    def _stop(self, _args: MusicArgs) -> str:
        """Stop playback and clear the style register; creations carry on."""
        try:
            outcome = self._program_factory().stop()
            self._pref_provider().confirm_stopped(outcome)
            message = f"♪ {outcome.display(self._marquee.stopped())}"
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        return json.dumps({"message": message, "applied": outcome.applied})

    def _play(self, args: MusicArgs) -> str:
        """Replay a Selection and record its genre."""
        return self._replay.play(args)

    def _advance(self, _args: MusicArgs) -> str:
        """User transport next -- step to the next finished track, held at the last."""
        return self._transport.advance()

    def _prev(self, _args: MusicArgs) -> str:
        """User transport prev -- step the replay cursor back one part."""
        return self._transport.prev()

    def _pause(self, _args: MusicArgs) -> str:
        """Suspend the active source in place (transport pause)."""
        return self._transport.pause()

    def _resume(self, _args: MusicArgs) -> str:
        """Continue a suspended source (transport resume)."""
        return self._transport.resume()

    def _list(self, _args: MusicArgs) -> str:
        """List saved albums with their tags and ready/total part counts."""
        return self._replay.saved()

    def _status(self, _args: MusicArgs) -> str:
        """Report what the daemon is playing, read fresh on every call.

        A query verb, not a control action: the caller gets the same
        :class:`MusicStateView` fields the ``status`` tool reports, plus the
        one-line summary :class:`ProgramStatus` renders for every surface --
        the album, the format and the position, or why playback stopped.
        Status leads with playback, then lists creation notes: albums being
        made and albums with failed, unmade or unrecorded tracks. A daemon
        fault returns the ``{"error": ...}`` envelope instead, carrying no
        ``message``.
        """
        try:
            report = self._program_factory().status()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        state = MusicStateView.of(report).to_dict()
        return json.dumps({"message": f"♪ {report.summary()}", **state})

    def _new(self, args: MusicArgs) -> str:
        """Create one verbatim-prompt track into a fresh catalog album."""
        return self._catalog.new(args)

    def _get(self, args: MusicArgs) -> str:
        """Export a saved album into *dest*; return the written locator."""
        return self._catalog.get(args)

    def _remove(self, args: MusicArgs) -> str:
        """Delete a saved album by id (a playing album is refused)."""
        return self._catalog.remove(args)

    # The subcommand -> handler map: an explicit literal of the class's own
    # methods, never getattr-by-name (PY-TS-11 forbids introspective dispatch).
    _HANDLERS: ClassVar[dict[str, Callable[[MusicTool, MusicArgs], str]]] = {
        "on": _on,
        "stop": _stop,
        "play": _play,
        "next": _advance,
        "prev": _prev,
        "pause": _pause,
        "resume": _resume,
        "list": _list,
        "status": _status,
        "new": _new,
        "get": _get,
        "remove": _remove,
    }

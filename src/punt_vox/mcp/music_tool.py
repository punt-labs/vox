"""The single ``music`` ``mic`` tool: one subcommand-dispatched playback+catalog verb.

``vox <group> <subcommand>`` maps to the MCP tool ``<group>`` with its first
argument ``<subcommand>``; ``music`` is the reference. One :class:`MusicTool`
collapses what were seven tools (``music``/``music_play``/``music_list``/
``music_next`` plus the ``music_new``/``get``/``remove`` catalog verbs) behind a
``subcommand`` argument, routed through an explicit route table -- polymorphism
over an ``if``-ladder (PY-OO-6). Playback verbs drive the :class:`ProgramGateway`
seam; catalog verbs drive the :class:`CatalogGateway` seam, the same two seams
the ``vox music`` CLI hits, so both surfaces share one code path.

Held apart from ``server.py`` so that module stays under the module-size and
class-count thresholds, mirroring how ``audio_tools.py`` was split out.
"""

from __future__ import annotations

import json
from types import MappingProxyType
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.music_state_view import MusicStateView
from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_catalog import CatalogVerbs
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_replay import ReplayVerbs
from punt_vox.mcp.music_transport import TransportVerbs

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["MusicTool"]


@final
class MusicTool:
    """Dispatch one ``music`` subcommand to its playback or catalog handler.

    Holds the two gateway seams (playback + catalog) and the preference
    register as call-time providers, so a test that patches the server's
    module globals is honoured on the next call. It reads no session: every
    mood a verb uses arrives with the call. The DJ-booth marquee is owned
    outright. The subcommand selects a handler through ``_routes``, an
    explicit literal table built once per tool -- never ``getattr``-by-name
    (PY-TS-11). ``on``, ``stop`` and ``status`` are the tool's own methods;
    every other verb routes straight to the collaborator that owns it.
    """

    __slots__ = ("_marquee", "_pref_provider", "_program_factory", "_routes")
    _program_factory: Callable[[], ProgramGateway]
    _pref_provider: Callable[[], MusicPreference]
    _marquee: MusicMarquee
    _routes: Mapping[str, Callable[[MusicArgs], str]]

    def __new__(
        cls,
        program_factory: Callable[[], ProgramGateway],
        catalog_factory: Callable[[], CatalogGateway],
        pref_provider: Callable[[], MusicPreference],
    ) -> Self:
        """Create a music tool."""
        self = super().__new__(cls)
        self._program_factory = program_factory
        self._pref_provider = pref_provider
        self._marquee = MusicMarquee()
        catalog = CatalogVerbs(catalog_factory)
        transport = TransportVerbs(program_factory, self._marquee)
        replay = ReplayVerbs(program_factory, pref_provider, self._marquee)
        # The transport verbs and ``list`` take no arguments; each adapter
        # drops the parsed call so every route has one signature.
        self._routes = MappingProxyType(
            {
                "on": self._on,
                "stop": self._stop,
                "status": self._status,
                "play": replay.play,
                "list": lambda _args: replay.saved(),
                "next": lambda _args: transport.advance(),
                "prev": lambda _args: transport.prev(),
                "pause": lambda _args: transport.pause(),
                "resume": lambda _args: transport.resume(),
                "new": catalog.new,
                "get": catalog.get,
                "remove": catalog.remove,
            }
        )
        return self

    def dispatch(self, args: MusicArgs) -> str:
        """Run one ``music`` call; ``MusicArgs.TOOL_DESCRIPTION`` is its contract."""
        if (route := self._routes.get(args.subcommand)) is None:
            return MusicFault.rejecting(
                f"unknown music subcommand: {args.subcommand!r}"
            )
        return route(args)

    def _on(self, args: MusicArgs) -> str:
        """Start a creation of the album's tracks from the authored prompts.

        Returns at once with the tracks started, or the reason there are
        none. Nothing plays: ``play`` the album once a track is finished.

        The album's mood is the ``vibe`` passed with its prompts. The tool
        holds no session, because the session's stored vibe is whatever mood
        the session last held -- often a narrative from long before this
        album -- and it would tag the album and lead its auto-minted name.
        With no ``vibe`` the album is tagged by its style (and named by it
        when no ``title`` names it), and the reply carries a ``note`` saying so.
        """
        style = args.canonical_style
        request_vibe = StartRequest.canonical_tag(args.vibe)
        try:
            request = StartRequest(
                style=style,
                vibe=request_vibe,
                name=args.canonical_title,
                prompts=PromptSet.from_tool_args(args.base_prompt, args.variations),
            )
            outcome = self._program_factory().start(request)
            self._pref_provider().confirm_started(outcome, style, request_vibe)
            message = f"♪ {outcome.display(self._marquee.generating(style))}"
        except (ValueError, *DAEMON_ERRORS) as exc:  # malformed prompt or fault
            return MusicFault.of(exc)
        return json.dumps({**outcome.to_dict(), **request.notes(), "message": message})

    def _stop(self, _args: MusicArgs) -> str:
        """Stop playback and clear the style register; creations carry on."""
        try:
            outcome = self._program_factory().stop()
            self._pref_provider().confirm_stopped(outcome)
            message = f"♪ {outcome.display(self._marquee.stopped())}"
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        return json.dumps({"message": message, "applied": outcome.applied})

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

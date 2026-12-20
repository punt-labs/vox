"""The replay verbs of the ``music`` tool: ``play`` a saved album, ``list`` them.

Both read the daemon's catalog of saved albums -- ``list`` to show it, ``play``
to replay one and name its genre. A replay's reply depends on two daemon reads:
the ``select`` that plays the album, and -- when the request names no style --
the catalog lookup that names the genre now playing for the vibe hint.
The second read is a best-effort follow-up: its fault never fails a replay the
daemon already applied, but the reply warns that no vibe hint will follow.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.music_catalog_view import SavedAlbums
from punt_vox.core.types.programs.control import SelectionRequest
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.music_args import MusicArgs
    from punt_vox.mcp.music_phrases import MusicMarquee
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["ReplayVerbs"]

logger = logging.getLogger(__name__)

# The reply's note when the genre lookup failed: the style register is cleared,
# so the next vibe change carries no vibe hint. The wire text is the one
# clients already match on.
_GENRE_UNKNOWN = {"warning": "genre lookup failed; vibe hint suppressed"}


@final
class ReplayVerbs:
    """Replay or list saved albums on behalf of the ``music`` tool.

    The gateway and the preference register arrive as factories called per
    invocation, so a test that re-points either between calls is honoured on the
    next one. The marquee is shared with the dispatcher: one DJ voice.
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

    def play(self, args: MusicArgs) -> str:
        """Replay a Selection resolved by tags, an exact album id, or last-played.

        A call carrying no id and no tags is the bare ``play``: the daemon repeats
        the last-played album, and with none played yet the reject is rendered with
        the saved-album list (:meth:`_no_history`) rather than an arbitrary album.
        """
        request = SelectionRequest(
            style=args.style, vibe=args.vibe, name=args.name, id=args.album_id
        )
        gateway = self._gateway_factory()
        try:
            outcome = gateway.select(request)
        except (ValueError, *DAEMON_ERRORS) as exc:  # bad id / no match, or fault
            if request.is_empty:
                return self._no_history(str(exc), gateway)
            return MusicFault.of(exc)
        message = f"♪ {outcome.display(self._marquee.replay(request.name))}"
        reply = {"message": message, "applied": outcome.applied}
        try:
            self._pref_provider().confirm_selected(outcome, request, gateway.catalog)
        except DAEMON_ERRORS as exc:  # the replay applied; only its genre is unknown
            logger.warning("music play: genre lookup failed, style cleared: %s", exc)
            reply |= _GENRE_UNKNOWN
        return json.dumps(reply)

    def saved(self) -> str:
        """List saved albums with their tags and ready/total part counts."""
        try:
            summaries = self._gateway_factory().catalog()
        except DAEMON_ERRORS as exc:
            return MusicFault.of(exc)
        albums = SavedAlbums.marked(summaries)
        return json.dumps({"message": albums.announced(), "programs": albums.to_wire()})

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

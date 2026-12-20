"""The read-only music directive a vibe change returns while music is playing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, final

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["MusicHint"]

_UNKNOWN_MOOD = "the current session mood"
_MAX_VIBE_WORDS = 2


@final
@dataclass(frozen=True, slots=True)
class MusicHint:
    """An imperative directive telling the agent to make music for a new mood.

    The ``vibe`` tool returns this (read-only) whenever music is playing *and*
    its genre is known. A mood change is a new creation: the agent authors fresh
    ``(mood x style)`` prompts and calls ``music`` with ``subcommand="on"``,
    which starts a new album and switches, cancels and plays nothing. The album
    playing now keeps playing; the agent plays the new album once a track of it
    is finished. The ``vibe`` tool never drives playback or creation -- the hint
    is the whole coupling. A new album keeps the genre, so an unknown style
    yields no hint (see :meth:`for_status`).
    """

    # A cleared session mood (/vibe auto|off) has no value -- absence is the
    # documented state, so directive substitutes a neutral placeholder (PY-TS-14).
    _mood: str | None
    _style: str

    @classmethod
    def for_status(
        cls, status: ProgramStatus, mood: str | None, style: str | None
    ) -> Self | None:
        """Return a hint only when *status* is audible and *style* is known.

        A hint fires solely while music plays with a known genre. Idle is not
        playing, so an album for the new mood would be a surprise there. An
        unknown *style* (``None``) also returns ``None``: with no genre to name,
        a new album cannot keep it, and following the hint would silently
        switch to the default genre. Both are the documented "no hint"
        contract. A cleared mood (``/vibe auto``/``off``) still hints while
        music plays with a known style. A blank mood is a cleared one: it has
        zero words, which would pass the short-tag test and render ``vibe=""``,
        so the shared tag normaliser turns it into ``None``.
        """
        if not status.is_playing or style is None:
            return None
        return cls(_mood=StartRequest.canonical_tag(mood), _style=style)

    @property
    def style(self) -> str:
        """Return the known style the new album keeps."""
        return self._style

    @property
    def directive(self) -> str:
        """Return the imperative create-then-play instruction, naming the style."""
        # A JSON literal escapes every value, so no raw quote breaks the call.
        style = JsonObject.literal(self._style)
        mood = JsonObject.literal(self._mood or _UNKNOWN_MOOD)
        return (
            f"Music is playing (style={style}). Author 12 rich {style} x {mood} "
            f'prompts and call music(subcommand="on", style={style}, '
            f"{self._vibe_argument()}"
            "base_prompt=..., variations=[<12 genre-mood prompts>]) to create a "
            "new album; the current album keeps playing. When "
            'music(subcommand="list") shows a finished track in the new album, '
            'call music(subcommand="play", album_id=<its id>). Do it now.'
        )

    def _vibe_argument(self) -> str:
        """Return the ``vibe=...,`` argument the directive's ``on`` call passes.

        The vibe tags the new album and leads its auto-minted name, so it must
        be a tag, not a narrative. A mood already one or two words long is the
        tag itself. A longer mood leaves :attr:`StartRequest.VIBE_PLACEHOLDER`
        for the agent to replace; copied literally, ``music on`` refuses it.
        A cleared mood has nothing to tag with, so the call omits ``vibe`` and
        makes a style-only album, which the ``on`` reply's note explains.
        """
        if self._mood is None:
            return ""
        if len(self._mood.split()) <= _MAX_VIBE_WORDS:
            return f"vibe={JsonObject.literal(self._mood)}, "
        return f"vibe={JsonObject.literal(StartRequest.VIBE_PLACEHOLDER)}, "

    def music_state(self) -> dict[str, object]:
        """Return the observable music state the reply nests under ``music``."""
        return {"playing": True, "style": self._style}

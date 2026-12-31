"""The ``music_create`` tool: the script it takes and the creation it starts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.mcp.flat_tool import FlatTool
from punt_vox.mcp.music_faults import DAEMON_ERRORS, MusicFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.music_phrases import MusicMarquee
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["CreateArgs", "CreateVerb"]


@final
@dataclass(frozen=True, slots=True)
class CreateArgs:
    """The script of one ``music_create`` call: its prompts, and their album."""

    # The agent-facing tool description FastMCP serves; its Args section
    # names these fields, and each entry becomes that property's description.
    TOOL_DESCRIPTION: ClassVar[
        str
    ] = """Make an album from the prompts that you write; play nothing.

    It returns at once and the tracks are made in the background, so tell the
    user that the album is being made. When ``music_list`` or ``music_show``
    shows a finished track, call ``music_play`` with the album's id.

    vox never interprets a genre: you, the calling agent, author the prompts.
    ``base_prompt`` alone makes one track. For an album, also pass exactly 12
    literal, genre-accurate ``variations``, one for each track: track ``i`` is
    made from ``base_prompt`` and ``variations[i]``. Follow the
    ``music-create`` skill, which holds the authoring rules and one template
    for each genre. Without the skill, two rules still hold: vary within the
    genre (form, tempo, mode, lead instrument, mood), never drifting to
    genre-alien instruments; and never name an artist, band, composer or
    copyrighted work. ElevenLabs rejects those with ``bad_prompt``, so
    describe the music itself.

    To make the tracks that an outage left unmade, call again with the same
    prompts and the ``album_id`` as ``program``. Without ``program``, any
    change of the prompts, style, vibe or title makes a new album and is paid
    for again. A failed track is never made again. The same call twice makes
    nothing the second time: for another take, pass a new ``title``.

    Args:
        base_prompt: The music that every track shares, or the whole prompt of
            a single track.
        variations: The 12 track variations. Omit it to make one track.
        style: The genre, which the album is filed under.
        vibe: The album's own mood in one or two words, such as ``wintery``. It
            tags the album and leads its name when there is no ``title``.
        title: The title of a new album. Pass it only when the user named one:
            with the same prompts it goes on with the album of that title. The
            title of a full album made from other prompts is refused as in use;
            beside a partly made one, the new album gets the title and a number.
        program: The id or name of an album to add to. Each prompt that no
            track of the album was made from makes a new track, which gets the
            next free number. The album's name, tags and tracks stay.

    Returns:
        JSON string: ``{"message", "applied", "started", "album",
        "album_id"}``. ``started`` lists the tracks being made, and
        ``album_id`` is what ``music_play`` takes. An empty ``started`` comes
        with ``applied`` false and a "no tracks to make" message that says why:
        tell the user. A ``note`` is added when no ``vibe`` was passed. A
        malformed prompt or a daemon fault is an ``{"error": ...}`` envelope.
    """

    base_prompt: str
    # None: one track. A list, not a tuple, because the tool schema needs it.
    variations: list[str] | None = None
    # None for each of these: the caller named none.
    style: str | None = None
    vibe: str | None = None
    title: str | None = None
    program: str | None = None

    def request(self) -> StartRequest:
        """Return the creation that these arguments ask for.

        Raises:
            ValueError: If the prompts or the tags are malformed, or both a
                title and a program are given.
        """
        return StartRequest(
            style=self.style,
            vibe=self.vibe,
            name=self.title,
            prompts=PromptSet.from_tool_args(self.base_prompt, self.variations),
            program=self.program,
        )


@final
class CreateVerb:
    """Start making an album's tracks from an authored script.

    The album's mood is the ``vibe`` passed with its prompts, never the
    session's stored one: that is often a narrative from long before this album,
    and it would tag the album and lead its name.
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
        """Create the verb; both factories are called again on every use."""
        self = super().__new__(cls)
        self._gateway_factory = gateway_factory
        self._pref_provider = pref_provider
        self._marquee = marquee
        return self

    def function(self, name: str) -> Callable[..., str]:
        """Return the function to register as the tool *name*."""
        return FlatTool(
            CreateArgs, self.create, CreateArgs.TOOL_DESCRIPTION, name
        ).function()

    def create(self, args: CreateArgs) -> str:
        """Start the creation; return the tracks started, or why there are none."""
        try:
            request = args.request()
            outcome = self._gateway_factory().start(request)
        except (ValueError, *DAEMON_ERRORS) as exc:  # malformed script, or a fault
            return MusicFault.of(exc)
        self._pref_provider().confirm_started(outcome, request.style, request.vibe)
        message = f"♪ {outcome.display(self._marquee.generating(request.style))}"
        return json.dumps({**outcome.to_dict(), **request.notes(), "message": message})

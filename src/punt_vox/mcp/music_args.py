"""The bundled ``music`` tool arguments -- one frozen value object per call.

:class:`MusicArgs` is the input value object the single ``music`` MCP tool builds
from a call and hands to the matching subcommand handler. It is kept apart from
:class:`~punt_vox.mcp.music_tool.MusicTool` (the dispatcher) so each concern --
the arguments and their canonicalisation, versus the routing -- owns its own
module and neither grows the other past the size threshold.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Literal, final

from punt_vox.core.types.programs.control import SelectionRequest, StartRequest
from punt_vox.core.types.programs.prompts import PromptSet

__all__ = ["MusicArgs", "MusicSubcommand"]

MusicSubcommand = Literal[
    "on",
    "stop",
    "play",
    "next",
    "prev",
    "back",
    "forward",
    "pause",
    "resume",
    "shuffle",
    "repeat",
    "speed",
    "new",
    "list",
    "status",
    "get",
    "remove",
]


@final
@dataclass(frozen=True, slots=True)
class MusicArgs:
    """The raw ``music`` tool arguments bundled for a subcommand handler.

    One frozen value object per call (PY-OO-3) instead of a fan of loose
    parameters threaded through eight handlers; each handler reads only the
    fields it needs. The tag fields carry their own canonicalisation so a
    blank/whitespace tag is absent (``None``), never an explicit ``""`` the
    daemon would store while the panel reads it as no tag.
    """

    # The agent-facing tool description FastMCP serves; its Args section
    # names these fields, and each entry becomes that property's description.
    TOOL_DESCRIPTION: ClassVar[
        str
    ] = """Route one ``music`` call to its subcommand handler.

    Making and playing are separate. ``on`` starts a creation of an
    album's tracks and returns at once; it plays nothing, so tell the user
    the album is being made. Once ``list`` shows a finished track in that
    album, call ``play`` with its ``album_id``. Tracks play in the album's
    order, and playback stops after the last one unless repeat is on; one
    finished later takes its place in that order by itself. ``status``
    reports playback only; failed tracks, which are never made again, show
    in ``list``.

    ``shuffle``, ``repeat`` and ``speed`` are the user's saved choices for
    all music: they work with nothing playing, never interrupt what plays,
    and last through other albums and restarts. Change one only when the
    user asks, and say the new setting in one line.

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
            ``back``/``forward`` move 10 seconds within the track;
            ``shuffle``/``repeat``/``speed`` set how music plays, or report
            the setting when their value is left out;
            ``new``/``get``/``remove`` mutate the saved catalog; ``list``
            shows it and ``status`` reports what is playing.
        style: Style tag the album ``on`` makes is filed under, and the
            tag radio ``play`` selects by.
        vibe: The mood of the album ``on`` makes -- it tags the album
            and, with no ``title``, leads its name (omit it and the
            album is named from its style); the vibe tag radio for
            ``play``.
        name: Existing album handle ``play`` replays by name.
        title: Human album title the authoring verbs (``on``/``new``)
            give the album they create; it becomes the album's unique
            ``name`` and rides the ID3 ``TALB``/``TIT2`` frames.
        album_id: Bare album id for ``play``/``get``/``remove``.
        base_prompt: Authored base for ``on`` (with the 12 ``variations``)
            and the verbatim single prompt for ``new``.
        variations: The 12 ``on`` track variations; requires ``base_prompt``.
        dest: Destination directory ``get`` exports the album into.
        part: The track ``play`` starts at, from its beginning; tracks go on
            from there. It is the track's number among the album's
            finished tracks, from 1, as the window's Playing tab lists them.
            Omit it to start at the first.
        enabled: True or false turns ``shuffle`` or ``repeat`` on or off.
            Omit it to read the setting.
        speed: The speed ``speed`` sets, 1.0 to 1.5 in steps of 0.05, at the
            same pitch. Omit it to read the speed.

    Returns:
        JSON string: ``{"message", "applied", "started"}`` for ``on`` --
        ``started`` lists the tracks being made, ``album`` and
        ``album_id`` name the album they go into (the id is what ``play``
        takes), and an empty ``started`` comes with ``applied`` false and
        a "no tracks to make" message saying why, and a ``note`` is added
        when no ``vibe`` was passed;
        ``{"message", "applied"}`` for the playback verbs (``play``
        adds a ``warning`` when its genre lookup failed and no vibe hint
        will follow); ``{"message", "programs"}`` for ``list``, each album carrying
        ``making`` and the ``unmade`` track count;
        ``{"message", "program", "music_mode"}`` for ``status``;
        ``{"message", "shuffle", "repeat", "speed", "warning"}`` for the
        settings, where a ``warning`` that is not null says they are not
        saved, or could not be read: tell the user (``status`` has the same
        sentence in ``program.settings_warning`` and its message);
        ``{"album_id"}``/``{"album_id", "path"}``/``{"removed"}`` for the
        catalog verbs; and an ``{"error": ...}`` envelope on a daemon fault
        or malformed prompt. The playback verbs emit no agent prose; ``on``
        is reported to the user, because it plays nothing.
    """

    subcommand: MusicSubcommand
    style: str | None = None
    vibe: str | None = None
    name: str | None = None
    # The human album title the authoring verbs (``on``/``new``) give the album
    # they create; it becomes the album's unique ``name`` and rides the ID3.
    title: str | None = None
    album_id: str | None = None
    base_prompt: str | None = None
    # Wire-shaped optional list: the agent's 12-entry pool for ``on``, or absent
    # (PY-TS-14 -- the tool schema needs the list shape FastMCP builds).
    variations: list[str] | None = None
    dest: str | None = None
    part: int | None = None  # None: ``play`` starts at the first track
    enabled: bool | None = None  # None: ``shuffle``/``repeat`` report
    speed: float | None = None  # None: ``speed`` reports

    @property
    def canonical_style(self) -> str | None:
        """Return the style tag trimmed, or None when blank/absent."""
        return StartRequest.canonical_tag(self.style)

    @property
    def canonical_title(self) -> str | None:
        """Return the authored album title trimmed, or None when blank/absent.

        The authoring verbs (``on``/``new``) title the album they create; the
        title becomes the album's unique ``name`` and rides the ID3 ``TALB``
        frame. ``play`` addresses an *existing* album by ``name`` instead -- a
        different act, so the two words do not share one field.
        """
        return StartRequest.canonical_tag(self.title)

    def selection(self) -> SelectionRequest:
        """Return the replay selection these arguments name: tags, name or id."""
        return SelectionRequest(
            style=self.style,
            vibe=self.vibe,
            name=self.name,
            id=self.album_id,
            part=self.part,
        )

    def start_request(self) -> StartRequest:
        """Return the creation these arguments ask for, tags canonicalised.

        Raises:
            ValueError: If the authored prompts are malformed.
        """
        return StartRequest(
            style=self.canonical_style,
            vibe=StartRequest.canonical_tag(self.vibe),
            name=self.canonical_title,
            prompts=PromptSet.from_tool_args(self.base_prompt, self.variations),
        )

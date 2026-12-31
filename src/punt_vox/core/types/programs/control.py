"""The request and result value objects the surfaces exchange with the daemon.

The ProgramGateway vocabulary -- the ``StartRequest``/``SelectionRequest`` inputs,
the applied/rejected :class:`CommandOutcome`, and the :class:`ProgramSummary`
catalogue entry -- plain value objects with no I/O, shared by CLI, MCP, and fakes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import ClassVar, Self, final

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.vibe_label import VibeLabel
from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["CommandOutcome", "ProgramSummary", "SelectionRequest", "StartRequest"]

# The deferred catalog read a replay calls only when it must look its genre up.
type CatalogRead = Callable[[], Iterable[ProgramSummary]]


@final
@dataclass(frozen=True, slots=True)
class StartRequest:
    """The authoring input for making an album (the ``music create`` command).

    ``style`` and ``vibe`` tag the album, ``name`` binds a curated album, and
    ``prompts`` carries the agent's base + per-track variations. ``prompts`` is
    ``None`` when the caller supplied none; the daemon refuses that request,
    since vox writes no music prompt. ``program`` adds the script's tracks to an
    album that exists, whose name and tags then stay as they are.
    """

    # The note is fixed before voxd binds the album, and a create may resume one
    # made earlier, so it claims only what holds whichever album is bound.
    NO_VIBE_NOTE: ClassVar[str] = (
        "no vibe given; album tagged by style, and a new album is named by style only"
    )
    NO_VIBE_TITLED_NOTE: ClassVar[str] = (
        "no vibe given; a new album is tagged by style and named by its title,"
        " while an album resumed under that title keeps its own tags"
    )
    # What the agent-facing guidance writes where a short mood belongs. Copied
    # verbatim it would become the album's tag and name, so it is refused.
    VIBE_PLACEHOLDER: ClassVar[str] = "<the new mood in one or two words>"

    style: str | None = None
    # The album's own mood; None tags and names the album by its style
    vibe: str | None = None
    name: str | None = None
    prompts: PromptSet | None = None
    program: str | None = None  # id or name of the album to add to; None: by name

    @classmethod
    def from_wire(cls, payload: object) -> Self:
        """Return the request a script, or a message in the script's form, asks for.

        Raises:
            ValueError: If the payload is not an object, a field has the wrong
                type, or the prompts or tags are malformed.
        """
        prompts = PromptSet.from_wire(payload)
        fields = JsonObject.coerce(payload, "script")
        return cls(
            style=fields.opt_str("style"),
            vibe=fields.opt_str("vibe"),
            name=fields.opt_str("name"),
            prompts=prompts,
            program=fields.opt_str("program"),
        )

    def wire_fields(self) -> dict[str, object]:
        """Return the wire fields this request sets; absent ones stay off."""
        tags = {
            "style": self.style,
            "vibe": self.vibe,
            "name": self.name,
            "program": self.program,
        }
        fields: dict[str, object] = {k: v for k, v in tags.items() if v is not None}
        if self.prompts is not None:
            fields["base_prompt"] = self.prompts.base
            fields["variations"] = list(self.prompts.variations)
        return fields

    def __post_init__(self) -> None:
        """Trim every tag, so no request can carry a blank one.

        Canonicalisation belongs to the request, not to each surface that builds
        one: a caller that trimmed its own tags was one edit away from
        forgetting, and a forgotten trim is a CLI/MCP divergence no type check
        catches. Doing it here makes the blank tag unrepresentable instead.

        Raises:
            ValueError: If the vibe is :attr:`VIBE_PLACEHOLDER`, copied from the
                guidance instead of replaced by the album's mood, or the style
                has no usable text (``"!!!"``) to tag and name the album by, or
                both a program to add to and a title for a new one are given.
        """
        object.__setattr__(self, "program", self.canonical_tag(self.program))
        object.__setattr__(self, "style", self.canonical_tag(self.style))
        object.__setattr__(self, "vibe", self.canonical_tag(self.vibe))
        object.__setattr__(self, "name", self.canonical_tag(self.name))
        if self.program is not None and self.name is not None:
            msg = "pass a program or a title, not both: a title names a new album"
            raise ValueError(msg)
        if self._is_placeholder(self.vibe):
            msg = (
                f"vibe {self.vibe!r} is a placeholder: pass the album's mood in "
                "one or two words, or omit vibe to tag the album by its style"
            )
            raise ValueError(msg)
        if self.style is not None and not VibeLabel(self.style):
            msg = (
                f"style {self.style!r} has no usable text: pass a genre such as "
                "'trance', or omit style"
            )
            raise ValueError(msg)

    def notes(self) -> dict[str, str]:
        """Return the advisory fields a ``music create`` reply carries.

        A vibe is optional, but an album made without one has no mood: its vibe
        tag is its style. It is also named by its style, unless a title names
        it. Saying so in the reply, on both surfaces, keeps that from passing
        unnoticed. The note states only what holds for this request whether
        voxd mints the album or resumes one: an untitled resume matches the
        style tag but may carry an earlier title, and a titled resume keeps
        whatever tags the album was made with. A vibe
        with no usable text (``"!!!"``) is no vibe: voxd's ``VibeLabel``
        reduces it to nothing, so the same rule decides here. An album that is
        added to keeps its tags and its name, so there is nothing to say.
        """
        if self.program is not None:
            return {}
        if self.vibe is not None and VibeLabel(self.vibe):
            return {}
        titled = self.name is not None
        return {"note": self.NO_VIBE_TITLED_NOTE if titled else self.NO_VIBE_NOTE}

    @classmethod
    def _is_placeholder(cls, vibe: str | None) -> bool:
        """Return whether *vibe* is :attr:`VIBE_PLACEHOLDER`, however copied.

        Compared in the bounded, case-folded form voxd would tag the album
        with, so a copy that dropped the angle brackets or changed the case is
        still the placeholder and still refused.
        """
        if vibe is None:
            return False
        placeholder = VibeLabel(cls.VIBE_PLACEHOLDER).value.casefold()
        return VibeLabel(vibe).value.casefold() == placeholder

    @staticmethod
    def canonical_tag(value: str | None) -> str | None:
        """Return a trimmed tag, or ``None`` when it is absent or blank.

        The one boundary normaliser every request applies to a style/name/vibe
        tag, so a whitespace-only tag is treated as absent everywhere -- never an
        explicit ``""`` the daemon stores while the panel reads it as no tag, and
        never a source of CLI/MCP divergence.
        """
        return (value or "").strip() or None


@final
@dataclass(frozen=True, slots=True)
class SelectionRequest:
    """The replay input for playing a Selection (the ``music play`` command).

    ``id`` is the *specific-album* axis -- resolved id-or-name like the positional
    play path, distinct from the ``style``/``vibe``/``name`` tag axes and never
    folded into the tag filter. All fields optional: an all-``None`` request is
    the replay-last request (see :attr:`is_empty`), not an all-wildcard union.
    """

    style: str | None = None
    vibe: str | None = None
    name: str | None = None
    id: str | None = None  # specific album, resolved id-or-name; never a tag axis
    # The track to start at, counted from 1; None starts at the first. It says
    # where in the selection to start, not what is selected.
    part: int | None = None

    def __post_init__(self) -> None:
        """Trim every axis, ``id`` included, so no request can carry a blank one.

        The ``id`` axis is trimmed with the tag axes so a whitespace-only
        argument is absent rather than an album handle that matches nothing:
        ``play "  "`` is the bare replay-last, the same call ``play`` with no
        argument makes, and :attr:`is_empty` can be trusted to mean it.
        """
        canonical = StartRequest.canonical_tag  # the one normaliser, shared
        object.__setattr__(self, "style", canonical(self.style))
        object.__setattr__(self, "vibe", canonical(self.vibe))
        object.__setattr__(self, "name", canonical(self.name))
        object.__setattr__(self, "id", canonical(self.id))

    def wire_fields(self) -> dict[str, object]:
        """Return the ``program_select`` fields this request sets."""
        fields: dict[str, object] = {}
        if self.id is not None:
            fields["album_id"] = self.id
        if self.style is not None:
            fields["style"] = self.style
        if self.vibe is not None:
            fields["vibe"] = self.vibe
        if self.name is not None:
            fields["name"] = self.name
        if self.part is not None:
            fields["part"] = self.part
        return fields

    @property
    def is_empty(self) -> bool:
        """Return whether no album or tag axis is set -- the replay-last request.

        A bare ``play`` (``vox music play`` / ``mic:music play`` with no argument)
        carries nothing; the surface routes it to the last-played replay rather
        than an all-wildcard union radio.
        """
        return all(axis is None for axis in (self.style, self.vibe, self.name, self.id))

    def resolved_style(self, catalog: CatalogRead) -> str | None:  # None: a union
        """Return the single genre this replay selects, else ``None`` for a union.

        Names the *actual* album's style -- what is now playing -- rather than the
        tool's ``style`` arg, which is absent on an id/name/vibe replay. A match
        spanning more than one genre (or no match at all) has no single style to
        name: ``None``, so the caller clears the register instead of naming a wrong
        genre. An explicit ``style`` is returned outright only when no ``id`` is
        present; an ``id`` takes precedence, resolving the genre from the catalog.

        *catalog* is called only when the answer needs it, so a named style never
        costs a daemon round trip, and a fault from that call is never mistaken for
        a style-less union: it propagates, and the caller decides what an unknown
        genre means.
        """
        if self.style is not None and self.id is None:
            return self.style
        return self._single_style(s for s in catalog() if self._selects(s))

    def _selects(self, summary: ProgramSummary) -> bool:
        """Return whether *summary* is this replay's target: specific album, else tags.

        The ``id`` axis resolves id-or-name, as the positional play path does, so a
        name in the ``id`` slot still resolves its one album (and names its style)
        rather than matching nothing and clearing the register like a union radio.
        With no id each absent tag is a wildcard, the vibe bounded via ``VibeLabel``.
        """
        if self.id is not None:
            return self.id in (summary.id, summary.name)
        return (self.vibe is None or summary.vibe == VibeLabel(self.vibe).value) and (
            self.name is None or summary.name == self.name
        )

    @staticmethod
    def _single_style(matches: Iterable[ProgramSummary]) -> str | None:
        """Return the one distinct style among *matches*, else ``None``."""
        return next(iter(s)) if len(s := {m.style for m in matches}) == 1 else None


@final
@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """Whether the daemon applied a command, and a line describing the result.

    Queued commands receive a bare acknowledgement at enqueue, before the
    single writer applies them. A synchronous no-op reports
    ``applied=False`` and a reason in the command reply. ``music create`` also
    carries the track indices its creation started.
    """

    applied: bool
    message: str
    # None: not a creation command; () is a creation that started nothing.
    started: tuple[int, ...] | None = None
    # The album a creation made or resumed, as ``play`` addresses it; None for
    # any other command.
    album: str | None = None
    album_id: str | None = None

    @classmethod
    def ok(cls, message: str) -> Self:
        """Return an applied outcome carrying ``message``."""
        return cls(applied=True, message=message)

    @classmethod
    def playing(cls, album: str) -> Self:
        """Return an applied replay outcome naming the one *album* it plays."""
        return cls.ok(f"Playing {album}.")

    @classmethod
    def rejected(cls, message: str) -> Self:
        """Return a rejected outcome carrying ``message``."""
        return cls(applied=False, message=message)

    def display(self, applied_default: str) -> str:
        """Return the daemon's reason, or ``applied_default`` when it is silent."""
        return self.message or applied_default

    def to_dict(self) -> dict[str, object]:
        """Return the wire form; ``started`` only for a creation command."""
        record: dict[str, object] = {"applied": self.applied, "message": self.message}
        if self.started is not None:
            record["started"] = list(self.started)
        if self.album is not None and self.album_id is not None:
            record["album"] = self.album
            record["album_id"] = self.album_id
        return record


@final
@dataclass(frozen=True, slots=True)
class ProgramSummary:
    """One catalog album as a ``list`` renders it: id, tags, and part counts."""

    id: str
    style: str
    vibe: str
    format: str  # the human surface label -- "music" for a playlist
    ready: int  # playable Parts
    total: int = 0  # all Parts incl. failed; defaults to ready when unspecified
    name: str | None = None  # the curated handle, or None for a tag-addressed album
    failed: int = 0  # Parts whose creation failed; they are never made again
    last_failure: str | None = None  # the reason of the highest-index failure
    # Tracks made or failed whose manifest write failed: one line each.
    unrecorded: tuple[str, ...] = ()
    error: str | None = None  # why the album's manifest could not be read
    making: bool = False  # whether a creation is making the album's tracks now
    unmade: int = 0  # tracks an outage left unmade; music create retries
    last_unmade: str | None = None  # the latest known reason for the above

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse one catalogue entry (id, tags, counts) from the wire."""
        return cls(
            id=obj.require_str("id"),
            style=obj.require_str("style"),
            vibe=obj.require_str("vibe"),
            format=obj.require_str("format"),
            ready=obj.require_int("ready"),
            total=obj.opt_int("total") or 0,
            name=obj.opt_str("name"),
            failed=obj.opt_int("failed") or 0,
            last_failure=obj.opt_str("last_failure"),
            unrecorded=obj.opt_strings("unrecorded"),
            error=obj.opt_str("error"),
            making=obj.opt_bool("making") is True,
            unmade=obj.opt_int("unmade") or 0,
            last_unmade=obj.opt_str("last_unmade"),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the album record that the replies of both surfaces carry."""
        return {
            "id": self.id,
            "style": self.style,
            "vibe": self.vibe,
            "name": self.name,
            "format": self.format,
            "ready": self.ready,
            "total": self.total,
            "failed": self.failed,
            "last_failure": self.last_failure,
            "unrecorded": list(self.unrecorded),
            "error": self.error,
            "making": self.making,
            "unmade": self.unmade,
            "last_unmade": self.last_unmade,
        }

    def display_line(self) -> str:
        """Return a human-readable one-line summary of the album."""
        parts = max(self.total, self.ready)  # total counts ready+failed, or 0 unset
        handle = self.name or f"{self.style}--{self.vibe}"
        if self.error is not None:
            return f"{handle} [{self.id}] — unreadable: {self.error} [{self.format}]"
        counts = f"{self.ready}/{parts} part(s){self._shortfalls()}"
        return f"{handle} [{self.id}] — {counts} [{self.format}]"

    def _shortfalls(self) -> str:
        """Return what the album lacks -- being made, failed, unmade -- or nothing."""
        return self._making() + self._failures() + self._unmade()

    def _making(self) -> str:
        return ", being made" if self.making else ""

    def _failures(self) -> str:
        if not self.failed:
            return ""
        return f", {self.failed} failed (last: {self.last_failure or '-'})"

    def _unmade(self) -> str:
        if not self.unmade:
            return ""
        why = f" ({self.last_unmade})" if self.last_unmade else ""
        return f", {self.unmade} not made{why}; run music create to retry"

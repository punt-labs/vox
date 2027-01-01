"""The request and result value objects the surfaces exchange with the daemon.

The ProgramGateway vocabulary -- the ``StartRequest``/``SelectionRequest`` inputs,
the applied/rejected :class:`CommandOutcome`, and the :class:`ProgramSummary`
catalogue entry -- plain value objects with no I/O, shared by CLI, MCP, and fakes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, Self, cast, final

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.track_origin import NO_SOURCE, BasedOn, TrackOrigin
from punt_vox.core.types.programs.vibe_label import VibeLabel
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = [
    "CommandOutcome",
    "ProgramSummary",
    "SelectionRequest",
    "StartRequest",
    "not_blank",
]

_NO_NOTES: Final[Mapping[str, str]] = MappingProxyType({})


def not_blank(value: str, what: str) -> str:
    """Return the program or title *value* trimmed; *what* says which it is.

    A blank one is most often an empty shell variable. Taken as absent, it would
    make a new album or play another one, so it is refused.

    Raises:
        ValueError: If the value is blank.
    """
    if not (text := value.strip()):
        msg = f"the {what} is blank: name one, or leave it out where it is optional"
        raise ValueError(msg)
    return text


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
    NOT_RECORDED: ClassVar[str] = (
        "voxd did not record the user's request or the source, so the tracks being"
        " made will not have them: upgrade voxd and restart it"
    )
    SCRIPT_KEYS: ClassVar[tuple[str, ...]] = (
        "base_prompt",
        "variations",
        "style",
        "vibe",
        "user_request",
    )
    # What a script may not hold because the command line has an option for it.
    OPTIONS: ClassVar[frozenset[str]] = frozenset(
        {"program", "title", "based_on", "based_on_track"}
    )

    style: str | None = None
    # The album's own mood; None tags and names the album by its style
    vibe: str | None = None
    name: str | None = None
    prompts: PromptSet | None = None
    program: str | None = None  # id or name of the album to add to; None: by name
    user_request: str | None = None  # the user's own words; None: not told
    based_on: str | None = None  # id or name of the album this starts from, if any
    based_on_track: int | None = None  # one track of it; None: the whole album

    @classmethod
    def from_script(cls, script: object) -> Self:
        """Return the request that a script written by the user asks for.

        Raises:
            ValueError: If the script has no prompts, a malformed one, or a key
                that would otherwise be ignored.
        """
        cls._require_known_keys(script)
        request = cls.from_wire(script)
        if request.prompts is None:
            msg = (
                "pipe in a script: a JSON object with a base_prompt, and 12 variations "
                "for 12 tracks"
            )
            raise ValueError(msg)
        return request

    @classmethod
    def _require_known_keys(cls, script: object) -> None:
        """Raise ``ValueError`` on a key no script has; what is no object has none."""
        keys = cast("dict[str, object]", script) if isinstance(script, dict) else {}
        unknown = next((key for key in keys if key not in cls.SCRIPT_KEYS), None)
        if unknown is None:
            return
        advice = (
            f"use the option --{unknown.replace('_', '-')}"
            if unknown in cls.OPTIONS
            else f"its keys are {', '.join(cls.SCRIPT_KEYS)}"
        )
        msg = f"a script has no key {unknown!r}: {advice}"
        raise ValueError(msg)

    @classmethod
    def from_wire(cls, payload: object) -> Self:
        """Return the request that a message in the form of a script asks for.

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
            user_request=fields.opt_str("user_request"),
            based_on=fields.opt_str("based_on"),
            based_on_track=fields.opt_int("based_on_track"),
        )

    def wire_fields(self) -> dict[str, object]:
        """Return the wire fields this request sets; absent ones stay off."""
        given = {
            "style": self.style,
            "vibe": self.vibe,
            "name": self.name,
            "program": self.program,
            "user_request": self.user_request,
            "based_on": self.based_on,
            "based_on_track": self.based_on_track,
        }
        fields: dict[str, object] = {k: v for k, v in given.items() if v is not None}
        if self.prompts is not None:
            fields["base_prompt"] = self.prompts.base
            fields["variations"] = list(self.prompts.variations)
        return fields

    def __post_init__(self) -> None:
        """Trim every field, so no request can carry a blank one.

        A blank tag or user request is absent; a blank title, program or source is
        refused. The request does this, not each surface that builds one, so that
        the CLI and the MCP tool cannot differ.

        Raises:
            ValueError: If the vibe is :attr:`VIBE_PLACEHOLDER`, copied from the
                guidance instead of replaced by the album's mood, or the style
                has no usable text (``"!!!"``) to tag and name the album by, or
                the title, the program or the source is blank, or both a title
                and a program are given, or a source track without its album, or
                a text that the file of a track cannot keep.
        """
        for field, value in (
            ("program", self._named(self.program, "program")),
            ("name", self._named(self.name, "title")),
            ("based_on", self._named(self.based_on, "based_on")),
            ("style", self.canonical_tag(self.style)),
            ("vibe", self.canonical_tag(self.vibe)),
            ("user_request", self.canonical_tag(self.user_request)),
        ):
            object.__setattr__(self, field, value)
        if self.program is not None and self.name is not None:
            msg = "pass a program or a title, not both: a title names a new album"
            raise ValueError(msg)
        if self.based_on is None and self.based_on_track is not None:
            msg = "based_on_track needs based_on: name the album that has the track"
            raise ValueError(msg)
        self._require_usable_tags()
        self._require_lasting_texts()

    @staticmethod
    def _named(value: str | None, what: str) -> str | None:
        """Return the name *value* trimmed, or ``None`` when there is none."""
        return None if value is None else not_blank(value, what)

    def _require_lasting_texts(self) -> None:
        """Raise ``ValueError`` on a text that the file of a track cannot keep.

        A tag write fails on a text that UTF-8 cannot encode, and a reader drops
        what follows a NUL. Either would show only once the track is paid for.
        """
        texts = {
            "user_request": self.user_request,
            "style": self.style,
            "vibe": self.vibe,
            "title": self.name,
        }
        if self.prompts is not None:
            texts["base_prompt"] = self.prompts.base
            numbered = enumerate(self.prompts.variations, start=1)
            texts |= {f"variation {n}": text for n, text in numbered}
        for what, text in texts.items():
            # Half of a surrogate pair is the one thing UTF-8 cannot encode.
            if text and re.search("[\0\ud800-\udfff]", text):
                msg = f"{what} has a NUL or half of an emoji: remove it"
                raise ValueError(msg)

    def _require_usable_tags(self) -> None:
        """Raise ``ValueError`` on a copied placeholder or a style with no text."""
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

    def origin(self, accepted: datetime, source: BasedOn) -> TrackOrigin:
        """Return the record of how the tracks of this request are made.

        The style and the mood are the ones asked for, never the stand-ins that an
        album without them is tagged with. ``accepted`` is a time in UTC, and
        ``source`` is what ``based_on`` was found to name.
        """
        return TrackOrigin(
            base_prompt=self.prompts.base if self.prompts else "",
            style=self.style or "",
            mood=self.vibe or "",
            date=accepted.strftime("%Y-%m-%dT%H:%M:%SZ"),
            user_request=self.user_request or "",
            based_on=source,
        )

    def notes(self, outcome: CommandOutcome) -> dict[str, str]:
        """Return what a ``music create`` reply tells the user beside *outcome*."""
        return self._mood_note() | self._record_warning(outcome)

    def _record_warning(self, outcome: CommandOutcome) -> dict[str, str]:
        """Return a warning when the tracks being made lack what this request told.

        An older voxd ignores a request or a source that it does not know, and its
        reply lacks them too.
        """
        is_lost = (self.user_request and not outcome.user_request) or (
            self.based_on and not outcome.based_on.is_known
        )
        return {"warning": self.NOT_RECORDED} if outcome.started and is_lost else {}

    def _mood_note(self) -> dict[str, str]:
        """Return a note on how an album without a mood is tagged and named.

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

        The one boundary normaliser every request applies to a style or vibe
        tag, so a whitespace-only tag is treated as absent everywhere -- never an
        explicit ``""`` the daemon stores while the panel reads it as no tag, and
        never a source of CLI/MCP divergence.
        """
        return (value or "").strip() or None


@final
@dataclass(frozen=True, slots=True)
class SelectionRequest:
    """What the ``music play`` command asks for: a program, and where to start."""

    # An id, a name, a style or a mood; voxd tries them in that order. None
    # plays the last album again.
    program: str | None = None
    # The track to start at, counted from 1; None starts at the first.
    part: int | None = None

    def __post_init__(self) -> None:
        """Trim the word.

        Raises:
            ValueError: If it is blank: only leaving it out is the bare ``play``.
        """
        if self.program is not None:
            object.__setattr__(self, "program", not_blank(self.program, "program"))

    def wire_fields(self) -> dict[str, object]:
        """Return the ``program_play`` fields this request sets."""
        fields: dict[str, object] = {}
        if self.program is not None:
            fields["program"] = self.program
        if self.part is not None:
            fields["part"] = self.part
        return fields

    @property
    def is_empty(self) -> bool:
        """Return whether this is the bare ``play``, which repeats the last album."""
        return self.program is None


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
    # The style of what a ``play`` started; None when the albums it plays have
    # several, and for any other command.
    style: str | None = None
    # What a creation wrote into its tracks of the user's words and the source.
    user_request: str = ""
    based_on: BasedOn = NO_SOURCE

    @classmethod
    def ok(cls, message: str) -> Self:
        """Return an applied outcome carrying ``message``."""
        return cls(applied=True, message=message)

    @classmethod
    def playing(cls, album: str, style: str) -> Self:
        """Return an applied replay outcome naming the one *album* it plays."""
        return cls(applied=True, message=f"Playing {album}.", style=style)

    @classmethod
    def rejected(cls, message: str) -> Self:
        """Return a rejected outcome carrying ``message``."""
        return cls(applied=False, message=message)

    def display(self, applied_default: str) -> str:
        """Return the daemon's reason, or ``applied_default`` when it is silent."""
        return self.message or applied_default

    def to_dict(self, notes: Mapping[str, str] = _NO_NOTES) -> dict[str, object]:
        """Return the wire form, with only the fields that this command has.

        The user's words come last, after the *notes* of the surface and the source:
        they can be long, and what an agent sees of a long reply is its start.
        """
        record: dict[str, object] = {"applied": self.applied, "message": self.message}
        if self.style is not None:
            record["style"] = self.style
        if self.started is not None:
            record["started"] = list(self.started)
        if self.album is not None and self.album_id is not None:
            record["album"] = self.album
            record["album_id"] = self.album_id
        record |= notes
        if self.based_on.is_known:
            record["based_on"] = self.based_on.to_wire()
        if self.user_request:
            record["user_request"] = self.user_request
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
        if self._is_abandoned():
            return ", no tracks were made; run music create again"
        return self._making() + self._failures() + self._unmade()

    def _is_abandoned(self) -> bool:
        """Return whether no track exists, is coming, or has a known fault.

        A restart of the daemon leaves an album so when an outage had stopped its
        creation, because the reasons live only in memory.
        """
        return not (
            self.total or self.ready or self.making or self.unmade or self.unrecorded
        )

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

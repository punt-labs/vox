"""The on-disk album manifest -- the source of truth CLI, MCP, and daemon share.

An :class:`AlbumManifest` is the persisted description of one album: its unique
:class:`AlbumId`, its queryable :class:`AlbumTags`, the tz-aware ``created``
stamp, the hidden :class:`PromptFingerprint` of the authoring prompt-set, and the
ordered Parts. The directory name is *never* parsed back -- identity lives in the
manifest -- so a cosmetic slug collision is harmless. Deserialization is total:
it raises on a malformed record (PY-EH-8). :class:`ManifestDraft` is the
pre-``created`` record the store stamps and persists.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from itertools import count
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import PartRef
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_tags import (
    UNPROMPTED,
    AlbumTags,
    PromptFingerprint,
)
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from punt_vox.daemon.programs.part import Part

__all__ = ["AlbumManifest", "ManifestDraft"]


@final
class AlbumManifest:
    """The persisted description of one album -- id, tags, timestamp, and Parts."""

    __slots__ = ("_created", "_record")
    _record: ManifestDraft
    _created: datetime

    def __new__(cls, record: ManifestDraft, created: datetime) -> Self:
        """Create the manifest of ``record`` stamped ``created``, tags as given.

        The parts are kept in index order, and the draft's ``taken_names`` --
        which only steers :meth:`ManifestDraft.stamped`'s auto-name -- is
        dropped, so two manifests of the same album compare equal.
        """
        self = super().__new__(cls)
        parts = cls._sorted(record.parts)
        self._record = replace(record, parts=parts, taken_names=frozenset())
        self._created = created
        return self

    @staticmethod
    def _sorted(parts: tuple[PartEntry, ...]) -> tuple[PartEntry, ...]:
        """Return the parts ordered by intrinsic index (the stable manifest order)."""
        return tuple(sorted(parts, key=lambda entry: entry.index))

    @property
    def id(self) -> AlbumId:
        """Return the album's unique id."""
        return self._record.album_id

    @property
    def format(self) -> Format:
        """Return the Program format."""
        return self._record.fmt

    @property
    def tags(self) -> AlbumTags:
        """Return the album's queryable tags."""
        return self._record.tags

    def is_made_in(self, folder: str) -> bool:
        """Return whether ``folder`` is the name vox gave this album's folder.

        An album that vox named got its name after its folder.
        """
        unnamed = replace(self._record, tags=replace(self.tags, name=None))
        return folder in (self._record.locator, unnamed.locator)

    @property
    def created(self) -> datetime:
        """Return the tz-aware UTC creation timestamp."""
        return self._created

    @property
    def prompt_fingerprint(self) -> PromptFingerprint:
        """Return the fingerprint of the prompt-set that authored this album."""
        return self._record.fingerprint

    def script_tracks(self) -> int:
        """Return how many track numbers, from 1, belong to the album's own script.

        A track of it that is not made yet keeps its number. The script was a single
        prompt if a track was made from the whole of it.
        """
        own = self.prompt_fingerprint
        if own == UNPROMPTED:
            return 0
        prompts = (entry.prompt or "" for entry in self.parts)
        is_single = any(PromptFingerprint.from_prompts(p, ()) == own for p in prompts)
        return 1 if is_single else self.format.pool_size

    @property
    def parts(self) -> tuple[PartEntry, ...]:
        """Return every Part entry, ordered by intrinsic index."""
        return self._record.parts

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the domain Parts for the ready entries, ordered by index."""
        return tuple(entry.as_part() for entry in self._record.parts if entry.is_ready)

    def failed_parts(self) -> tuple[PartEntry, ...]:
        """Return the entries of the tracks that failed, ordered by index."""
        return tuple(e for e in self._record.parts if e.status is PartStatus.FAILED)

    def resolve_part(self, ref: PartRef) -> Part:
        """Return the ready Part whose intrinsic index matches ``ref``, else raise.

        Matches on the intrinsic manifest index, never list position:
        with a gap from a failed track (ready indices 1, 2, 4),
        ``playlist:4`` finds the index-4 Part, not the third ready one.

        Raises:
            ValueError: If the requested part does not exist in the manifest.
        """
        ready = self.ready_parts()
        for part in ready:
            if part.index == ref.index:
                return part
        available = ", ".join(str(part.index) for part in ready)
        album = self._record.album_id.value
        msg = f"album {album!r} has no part {ref.index}; ready: {available}"
        raise ValueError(msg)

    @property
    def mp3_count(self) -> int:
        """Return how many MP3s the folder held when it was last indexed."""
        return len(self.ready_parts()) + self._record.skipped

    def next_index(self) -> int:
        """Return the 1-based index the next recorded Part will take."""
        return 1 + max((entry.index for entry in self._record.parts), default=0)

    def with_part(self, entry: PartEntry) -> AlbumManifest:
        """Return a successor with ``entry``, in place of any with its file.

        The number is ``entry``'s: another file that was given it meanwhile, as an
        arriving file moves those after it, goes after the last one with its prompt,
        and after the numbers of the album's own script.
        """
        others = [e for e in self._record.parts if e.file != entry.file]
        last = max(self.script_tracks(), *(e.index for e in (*others, entry)))
        after = count(last + 1)
        kept = (
            replace(e, index=next(after)) if e.index == entry.index else e
            for e in others
        )
        record = replace(self._record, parts=(*kept, entry))
        return AlbumManifest(record, self._created)

    def reindexed(
        self, tags: AlbumTags, parts: tuple[PartEntry, ...], skipped: int
    ) -> AlbumManifest:
        """Return a successor holding what the folder was found to hold."""
        record = replace(self._record, tags=tags, parts=parts, skipped=skipped)
        return AlbumManifest(record, self._created)

    def copied(self, album_id: AlbumId, tags: AlbumTags) -> AlbumManifest:
        """Return the manifest of a copy of this album, with an id and tags of its own.

        It is dated just before the original: ``music create`` goes on with the
        newest album made from its prompts, and must not pay for the copy's missing
        tracks.
        """
        record = replace(self._record, album_id=album_id, tags=tags)
        return AlbumManifest(record, self._created - timedelta(microseconds=1))

    def to_json(self) -> str:
        """Return the pretty-printed JSON serialization."""
        record = self._record
        wire: dict[str, object] = {
            "id": record.album_id.value,
            "format": record.fmt.value,
            "tags": record.tags.to_dict(),
            "created": self._created.isoformat(),
            "prompt_fingerprint": record.fingerprint.value,
            "parts": [entry.to_dict() for entry in record.parts],
        }
        if record.skipped:
            wire["skipped"] = record.skipped
        return JsonObject(wire, "manifest").pretty()

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Parse a manifest from JSON, raising ``ValueError`` on a bad record.

        Raises:
            ValueError: If the JSON or any required manifest field is invalid.
        """
        return cls.from_wire(JsonObject.parse(text, "manifest"))

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a manifest from a wire object, raising on a malformed record.

        Total (PY-EH-8): it requires ``id``/``tags``/``created``/
        ``prompt_fingerprint`` and raises on a missing or malformed field.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        record = ManifestDraft(
            album_id=AlbumId(obj.require_str("id")),
            fmt=Format(obj.require_str("format")),
            tags=AlbumTags.from_wire(obj.require_object("tags")),
            fingerprint=PromptFingerprint(obj.require_str("prompt_fingerprint")),
            parts=tuple(
                PartEntry.from_wire(JsonObject.coerce(item, "manifest.parts"))
                for item in obj.require_list("parts")
            ),
            skipped=obj.opt_int("skipped") or 0,
        )
        return cls(record, datetime.fromisoformat(obj.require_str("created")))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AlbumManifest):
            return NotImplemented
        return self._identity() == other._identity()

    def __hash__(self) -> int:
        return hash((AlbumManifest, *self._identity()))

    def __repr__(self) -> str:
        record = self._record
        return f"AlbumManifest(id={record.album_id!s}, parts={len(record.parts)})"

    def _identity(self) -> tuple[ManifestDraft, datetime]:
        return (self._record, self._created)


@final
@dataclass(frozen=True, slots=True)
class ManifestDraft:
    """A pre-``created`` album record: the store stamps the clock and persists it.

    The caller hands the store an id, tags, the authoring fingerprint, and any
    seed parts; the store owns the clock, stamping ``created = now(UTC)`` when it
    materialises the manifest. Keeping ``created``
    off the draft means no caller can forge a creation time.
    """

    album_id: AlbumId
    tags: AlbumTags
    fingerprint: PromptFingerprint
    fmt: Format = Format.PLAYLIST
    parts: tuple[PartEntry, ...] = field(default_factory=tuple)
    skipped: int = 0  # MP3s in the folder that could not be read
    # Names already in use when this draft is minted -- the auto-name is
    # disambiguated against them so two same-tag pools never collide by name.
    taken_names: frozenset[str] = frozenset()

    @property
    def locator(self) -> str:
        """Return the ``<slug>-<id>`` directory name the store materialises into."""
        return f"{self.tags.slug()}-{self.album_id.value}"

    def stamped(self, created: datetime) -> AlbumManifest:
        """Return the manifest for this draft stamped with ``created``.

        The store is the sole clock owner: it calls this with
        ``datetime.now(UTC)`` at materialisation, which also stamps an unnamed
        pool's auto-name -- disambiguated against ``taken_names`` -- here so a
        generated pool is never persisted nameless or with a colliding name.
        """
        named = replace(self, tags=self.tags.with_auto_name(created, self.taken_names))
        return AlbumManifest(named, created)

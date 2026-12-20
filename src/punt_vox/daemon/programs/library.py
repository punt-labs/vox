"""The music catalog authoring seam -- new/remove/manifest, distinct from playback.

``MusicLibrary`` owns the catalog *mutations* the CLI/MCP ``music`` verbs need,
kept apart from the playback-oriented :class:`ProgramService` so authoring a track
never touches the running Program. It shares the one live :class:`Catalog` and
:class:`ProgramStore` with the service, so a freshly authored album shows in
``list`` and resolves for ``play``/``get`` at once, and a removed one vanishes
from both.

:meth:`new` grows the catalog by one single-track album and leaves playback
untouched; a generation rejection leaves the catalog unchanged; :meth:`remove`
refuses an album a creation is writing into or the playing selection spans.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_reservation import AlbumReservation
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.store import PartStore, ProgramStore

__all__ = ["MusicLibrary"]

# A hand-authored ``music new`` track has no vibe/style classification; it lands
# under one neutral tag so the whole authored-track set groups together in
# ``music list`` without colliding with a generated vibe pool.
_AUTHORED_TAG: Final = "custom"


@final
class MusicLibrary:
    """Author, describe, resolve, and remove catalog albums (never the Program)."""

    __slots__ = ("_catalog", "_producer", "_root", "_store")

    _catalog: Catalog
    _store: ProgramStore
    _root: Path
    _producer: Producer

    def __new__(
        cls, catalog: Catalog, store: ProgramStore, root: Path, producer: Producer
    ) -> Self:
        """Create a music library."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._store = store
        self._root = root
        self._producer = producer
        return self

    def reserve(self, prompt: str, name: str | None) -> AlbumReservation:
        """Validate the prompt and reserve the curated name before any generation.

        All pre-generation input rejection is synchronous and happens here: an
        empty prompt, or a curated name already taken or held by another in-flight
        ``new``, raises ``ValueError`` (``MusicNewBadPrompt``). A wire caller runs
        this *before* acking, so a malformed or duplicate request never receives a
        ``generating`` ack it will only fail after. The returned reservation holds
        the name until its context exits (see :meth:`produce`).

        Raises:
            ValueError: If the requested album name is blank.
        """
        clean = prompt.strip()
        if not clean:
            raise ValueError("empty prompt")
        tags = AlbumTags(style=_AUTHORED_TAG, vibe=_AUTHORED_TAG, name=name)
        return self._catalog.reservations.hold(clean, tags)

    async def produce(self, reservation: AlbumReservation) -> AlbumId:
        """Generate the reserved album's one track and catalog it; return its id.

        ``MusicNew`` proper: mint the id, file the album with its one Part, leave
        the running Program untouched. The prompt and curated name were already
        validated and held by :meth:`reserve`; the caller owns releasing the
        reservation (its context manager) on every path, so a rejection here
        (``MusicNewBadPrompt``) frees the name and leaves the Catalog unchanged.

        Raises:
            ValueError: If generation is rejected or the album destination collides.
            OSError: If the album or its audio cannot be written.
        """
        # The folder exists before its track does: the id is held from its
        # minting so no listing shows, and no remove deletes, an album still
        # being made.
        with self._catalog.minting() as album_id:
            draft = ManifestDraft(
                album_id=album_id,
                tags=reservation.tags,
                fingerprint=PromptFingerprint.from_prompts(reservation.prompt, ()),
                taken_names=self._catalog.taken_names(),
            )
            store = await self._materialise(draft, reservation.prompt)
            self._catalog.add(Album(store.manifest(), draft.locator, self._store))
        return album_id

    async def new(self, prompt: str, name: str | None) -> AlbumId:
        """Create one track into a fresh album in one call: reserve, generate, file.

        A convenience over :meth:`reserve` + :meth:`produce` for callers that do
        not interpose work -- a wire ``generating`` ack -- between reserving the
        name and generating. Rejection semantics are identical: an empty prompt, a
        duplicate curated name, or a generation rejection raises ``ValueError`` and
        leaves the Catalog unchanged, and the held name is always released.

        Raises:
            ValueError: If the prompt, reserved name, or generation request is rejected.
            OSError: If the album or its audio cannot be written.
        """
        with self.reserve(prompt, name) as reservation:
            return await self.produce(reservation)

    def album_dir(self, album: Album) -> Path:
        """Return the directory that holds *album*'s manifest and parts."""
        return self._root / album.locator

    def locate_part(self, album_id: AlbumId, part_name: str) -> PartLocation:
        """Return where the catalog album keeps *part_name*, still unchecked.

        The album directory comes from the catalog and is trusted; *part_name*
        comes from the caller, so whoever opens the file checks that it stays
        inside the directory and is a regular file.

        Raises:
            ValueError: If the catalog holds no such album.
        """
        return PartLocation(self._root / self.album(album_id).locator, part_name)

    def remove(self, album_id: AlbumId, *, blocked: frozenset[str]) -> None:
        """Delete a catalog album, refusing one that plays or is being made.

        ``MusicRemove``: refused (``ValueError``) when ``music new`` is still
        making the album, or when ``blocked`` -- the folders the active
        pool/selection and the creations hold (D-2) -- names it. A creation
        names the folder it began in, which a sync may have renamed since, so
        a blocked folder protects the album its ``-<id>`` suffix names.
        Otherwise the album's folder and every part are removed and the
        catalog forgets it.

        Raises:
            ValueError: If the album is protected from deletion, or a sync kept
                moving its folder while it was being removed.
            OSError: If the root cannot be listed or the folder deleted.
        """
        album = self.album(album_id)
        if album.locator in blocked or album_id in self._blocked_ids(blocked):
            msg = (
                f"album {album_id.value} is playing, about to play, or being made;"
                " stop playback or wait for its tracks to finish, then remove it"
            )
            raise ValueError(msg)
        album.delete()
        self._catalog.remove(album_id)

    @staticmethod
    def _blocked_ids(blocked: frozenset[str]) -> frozenset[AlbumId]:
        """Return the album ids the ``-<id>`` suffixes of ``blocked`` folders name."""
        return frozenset(
            album_id
            for locator in blocked
            if (album_id := AlbumId.try_from(locator.rpartition("-")[2])) is not None
        )

    async def _materialise(self, draft: ManifestDraft, prompt: str) -> PartStore:
        """Create the album directory and generate its Part, returning the store.

        A failure *after* this call created the directory discards it so no orphan
        is left. A locator collision (``FileExistsError`` from
        ``mkdir(exist_ok=False)``) means the directory already existed -- this
        call did NOT create it, so the pre-existing album is left intact and the
        collision is surfaced as a ``ValueError``. A provider rejection becomes a
        ``ValueError``; any other post-create ``OSError`` re-raises after discard.
        """
        try:
            store = self._store.create(draft)
            await self._generate(self._producer, store, prompt)
        except FileExistsError as exc:
            msg = f"album directory {draft.locator!r} already exists"
            raise ValueError(msg) from exc
        except (
            ProducerBadInputError,
            ProducerTransientError,
            ProducerUnavailableError,
        ) as exc:
            self._discard(draft.locator)
            raise ValueError(str(exc)) from exc
        except OSError:
            self._discard(draft.locator)
            raise
        return store

    @staticmethod
    async def _generate(producer: Producer, store: PartStore, prompt: str) -> None:
        """Have ``producer`` make the one Part into the album, and record it ready."""
        tags = store.manifest().tags
        handle = tags.name or _AUTHORED_TAG
        target = store.write_target(1)
        spec = PartSpec(
            prompt=prompt,
            index=1,
            tags=PartTags(
                title=handle, album=handle, genre=tags.style, index=1, total=1
            ),
        )
        await producer.produce(spec, target)
        store.record(PartEntry(1, target.name, PartStatus.READY, prompt=prompt))

    def _discard(self, locator: str) -> None:
        """Best-effort remove a half-authored album directory after a failed gen."""
        with contextlib.suppress(OSError, LookupError):
            self._store.delete(locator)

    def album(self, album_id: AlbumId) -> Album:
        """Return the catalog album for ``album_id`` or raise the clean not-found.

        An album ``music new`` is still making is not filed yet, so it is
        refused here, by name, before any verb can reach its folder.

        Raises:
            ValueError: If the catalog holds no such album, or is making it.
        """
        return self._catalog.require(album_id)

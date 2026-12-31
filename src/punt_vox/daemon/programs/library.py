"""The music catalog authoring seam -- new/remove/manifest, distinct from playback.

``MusicLibrary`` owns the catalog *mutations* the CLI/MCP ``music`` verbs need,
kept apart from the playback-oriented :class:`ProgramService` so authoring a track
never touches the running Program. It shares the one live :class:`Catalog` and
:class:`ProgramStore` with the service, so a freshly authored album shows in
``list`` and resolves for ``play``/``get`` at once, and a removed one vanishes
from both.

:meth:`new` grows the catalog by one single-track album and leaves playback
untouched; a generation rejection leaves the catalog unchanged; :meth:`remove`
deletes an album that nothing uses any more.
"""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.authored_track import AuthoredTrack
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.creation.staged_track import StagedTrack
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_reservation import AlbumReservation
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.store import PartStore, ProgramStore

__all__ = ["MusicLibrary"]

logger = logging.getLogger(__name__)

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
            ValueError: If the track cannot be made or saved, or its folder exists.
            OSError: If the album's folder or manifest cannot be written.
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
            self._catalog.add(await self._materialise(draft, reservation))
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
            OSError: If the album's folder or manifest cannot be written.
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

    def remove(self, album_id: AlbumId) -> None:
        """Delete a catalog album: its folder, every part, and its catalog entry.

        The caller first stops whatever still uses the album
        (:meth:`ProgramService.release`).

        Raises:
            ValueError: If the catalog holds no such album, or a sync kept
                moving its folder while it was being removed.
            OSError: If the root cannot be listed or the folder deleted.
        """
        self.album(album_id).delete()
        self._catalog.remove(album_id)

    async def _materialise(
        self, draft: ManifestDraft, reservation: AlbumReservation
    ) -> Album:
        """Create the album directory and generate its Part, returning the album.

        A failure *after* this call created the directory discards it so no orphan
        is left.

        Raises:
            ValueError: If the track cannot be made or saved; the message says why.
            OSError: If the folder or its manifest cannot be written.
        """
        album = self._created(draft)
        track = AuthoredTrack(reservation.prompt, reservation.tags.name or "")
        try:
            return await self._made(track, album)
        except (
            ProducerBadInputError,
            ProducerTransientError,
            ProducerUnavailableError,
            RuntimeError,  # the provider answered without any audio
        ) as exc:
            self._discard(album)
            raise ValueError(str(exc)) from exc
        except OSError as exc:
            self._discard(album)
            msg = f"cannot write a track's audio: {exc.strerror or 'disk error'}"
            raise ValueError(msg) from exc

    def _created(self, draft: ManifestDraft) -> Album:
        """Create the album's folder with its first manifest, or leave no folder.

        A locator collision (``FileExistsError`` from ``mkdir(exist_ok=False)``)
        means the directory already existed -- this call did NOT create it, so the
        pre-existing album is left intact.

        Raises:
            ValueError: If the folder already exists.
            OSError: If the folder or its manifest cannot be written.
        """
        try:
            store = self._store.create(draft)
        except FileExistsError as exc:
            msg = f"album directory {draft.locator!r} already exists"
            raise ValueError(msg) from exc
        except OSError:
            with contextlib.suppress(OSError):
                self._store.delete(draft.locator)
            raise
        return Album(store.manifest(), draft.locator, self._store)

    async def _made(self, track: AuthoredTrack, album: Album) -> Album:
        """Make ``track`` outside the album's folder, then save it where that is now.

        The request takes minutes, and the folder can be renamed meanwhile.

        Raises:
            ValueError: If the finished track cannot be tagged or saved. The message
                names the audio file, which is left for the user: it is paid for.
            OSError: If the audio cannot be written.
        """
        staged = StagedTrack(album.open().write_target(1).name)
        try:
            entry = await track.make(self._producer, album.manifest.tags, staged.path)
        except OSError as exc:
            if not staged.path.exists():
                raise
            self._discard(album)
            raise self._left(staged, "tagged", exc, "disk error") from exc
        try:
            store = self._opened(album)
            staged.save_as(store.write_target(entry.index))
            store.record(entry)
        except (OSError, ValueError, AlbumNotFoundError) as exc:
            self._discard(album)
            why = "its folder cannot be used"
            raise self._left(staged, "saved", exc, why) from exc
        return Album(store.manifest(), album.locator, self._store)

    @staticmethod
    def _left(
        staged: StagedTrack, undone: str, exc: Exception, otherwise: str
    ) -> ValueError:
        """Leave the paid audio on disk; return the error that says where it is.

        ``undone`` is what could not be done to it. ``otherwise`` is the reason
        given when the system names none.
        """
        audio = staged.keep()
        logger.error("music: %s could not be %s: %s", audio, undone, exc)
        # The system's words alone: an error's full text names host paths.
        reason = exc.strerror if isinstance(exc, OSError) else None
        msg = f"the track was made but could not be {undone} ({reason or otherwise})"
        return ValueError(f"{msg}; its audio is in {audio}")

    def _opened(self, album: Album) -> PartStore:
        """Open ``album``, whatever its folder has been renamed to.

        The catalog does not list an album still being made, so a folder whose name
        no longer ends in the id is looked for on disk.

        Raises:
            AlbumNotFoundError: If no folder holds the album.
            OSError: If the folders or the manifest cannot be read.
        """
        try:
            return album.open()
        except AlbumNotFoundError:
            for found in self._store.scan():
                if found.id == album.id:
                    album.follow(found)
                    return album.open()
            raise

    @staticmethod
    def _discard(album: Album) -> None:
        """Best-effort remove a half-authored album's folder after a failed gen."""
        with contextlib.suppress(OSError, LookupError, ValueError):
            album.delete()

    def named(self, ref: str) -> Album:
        """Return the catalog album ``ref`` names, by id or by name.

        Raises:
            ValueError: If the catalog holds no such album, or is making it.
        """
        return self._catalog.named(ref)

    def album(self, album_id: AlbumId) -> Album:
        """Return the catalog album for ``album_id`` or raise the clean not-found.

        An album ``music new`` is still making is not filed yet, so it is
        refused here, by name, before any verb can reach its folder.

        Raises:
            ValueError: If the catalog holds no such album, or is making it.
        """
        return self._catalog.require(album_id)

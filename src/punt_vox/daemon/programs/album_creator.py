"""Turn a ``music create`` request into a bound album and a running creation."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.track_origin import NO_SOURCE, BasedOn
from punt_vox.core.types.programs.vibe_label import VibeLabel
from punt_vox.daemon.programs.album_binder import AlbumBinder
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.creation import AlbumRequest, AlbumTally, CreationStart
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.control import StartRequest
    from punt_vox.core.types.programs.prompts import PromptSet
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.audio_tags import AudioTags
    from punt_vox.daemon.programs.catalog import Album, Catalog
    from punt_vox.daemon.programs.creation import Creations
    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore, ProgramStore

__all__ = ["AlbumCreator", "FollowedAlbum"]

logger = logging.getLogger(__name__)

_DEFAULT_STYLE: Final = "ambient"
_NO_PROMPTS: Final = (
    "music needs prompts: pass a script with a base_prompt written for the style,"
    " and 12 variations of it for an album of 12 tracks"
)


@final
class FollowedAlbum:
    """An album's parts, in whichever folder the album is now.

    A creation runs for minutes, and its album's folder can be renamed meanwhile.
    The catalog finds the folder by the album's id, so each call goes to it. Every
    method raises ``AlbumNotFoundError`` once the catalog no longer has the album,
    but for the two that are given the file to read.
    """

    __slots__ = ("_album_id", "_catalog", "_locator", "_store")
    _catalog: Catalog
    _album_id: AlbumId
    _locator: str  # the folder ``_store`` opened
    _store: PartStore

    def __new__(cls, catalog: Catalog, album: Album) -> Self:
        """Open ``album`` where it is now.

        Raises:
            AlbumNotFoundError: If no folder holds the album.
            OSError: If its manifest cannot be read.
            ValueError: If its manifest is damaged.
        """
        self = super().__new__(cls)
        self._catalog = catalog
        self._album_id = album.id
        self._store = album.open()
        self._locator = album.locator
        return self

    def _here(self) -> PartStore:
        """Return the album's folder, opened again if it has another name now.

        One whose manifest a sync is still bringing cannot be opened yet: the old
        folder is returned, so a write fails and is tried again later.

        Raises:
            AlbumNotFoundError: If the album has gone.
        """
        album = self._catalog.by_id(self._album_id)
        if album is None:
            msg = f"album {self._album_id} is not in the music folder any more"
            raise AlbumNotFoundError(msg)
        if album.locator != self._locator:
            try:
                self._store = album.open()
            except (OSError, ValueError) as exc:
                logger.warning("music: cannot open %s: %s", album.locator, exc)
            else:
                self._locator = album.locator
        return self._store

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the ready Parts, ordered by intrinsic index."""
        return self._here().ready_parts()

    def next_index(self) -> int:
        """Return the 1-based index the next recorded Part will take."""
        return self._here().next_index()

    def write_target(self, index: int) -> Path:
        """Return where the audio of the Part at ``index`` belongs now."""
        return self._here().write_target(index)

    def tags_of(self, audio: Path) -> AudioTags:
        """Return the tags of ``audio``, or none, wherever the album is now."""
        return self._store.tags_of(audio)

    # None: the audio could not be measured, which stops nothing.
    def length_of(self, audio: Path) -> int | None:
        """Return the milliseconds ``audio`` plays, wherever the album is now."""
        return self._store.length_of(audio)

    def record(self, entry: PartEntry) -> None:
        """Append ``entry`` to the manifest and persist it durably."""
        self._here().record(entry)

    def manifest(self) -> AlbumManifest:
        """Return the current manifest."""
        return self._here().manifest()

    def prepare(self) -> None:
        """Ensure the backing storage exists before a write."""
        self._here().prepare()


@final
class AlbumCreator:
    """Bind or mint the album a request names and start making its tracks.

    The creation side of the service: it writes into the catalog and the
    store and reads nothing that plays.
    """

    __slots__ = ("_binder", "_catalog", "_creations")
    _binder: AlbumBinder
    _catalog: Catalog
    _creations: Creations

    def __new__(
        cls, catalog: Catalog, store: ProgramStore, creations: Creations
    ) -> Self:
        """Create an album creator over the shared catalog and store."""
        self = super().__new__(cls)
        self._binder = AlbumBinder(catalog, store, creations)
        self._catalog = catalog
        self._creations = creations
        return self

    def create(self, request: StartRequest) -> CreationStart:
        """Bind or mint the album and start making its missing tracks.

        Returns the indices being made -- or why there are none -- at once:
        no track is waited for. The script decides how many there are.
        A program names the album to add to: it gets the tracks of the script that
        it has none of, by their prompts. Otherwise a title resumes the album
        of that name (or mints an auto-suffixed one), else the newest album
        matching the ``(style, vibe)`` tags and the prompt fingerprint resumes,
        and a mismatch mints a fresh album.

        Every check runs before the album is bound, so a refused request mints
        no album and holds no track.

        Raises:
            ValueError: If no prompts were given (vox writes no music prompt),
                the program or the source does not exist, the title belongs to a
                full album of other prompts, or the daemon settings hold an
                invalid value.
            OSError: If the daemon settings file cannot be read or the album's
                folder cannot be listed.
        """
        prompts = request.prompts
        if prompts is None:
            raise ValueError(_NO_PROMPTS)
        source = self._source(request)
        self._creations.check_settings()
        origin = request.origin(datetime.now(UTC), source)
        album = self._album(request, prompts)
        store = FollowedAlbum(self._catalog, album)
        # The title of an album of one track is that track's title too.
        title = (request.name or "") if prompts.track_count == 1 else ""
        job = AlbumRequest(store, album.manifest.tags, prompts, title, origin=origin)
        indices = self._creations.start(album.id, job, adds=request.program is not None)
        if indices:
            return CreationStart.started(
                album.manifest.tags, indices, album_id=album.id.value, origin=origin
            )
        held = album.id in self._creations.making()
        lost = len(self._creations.unrecorded(album.id))
        manifest = store.manifest()
        ready = len(manifest.ready_parts())
        return CreationStart.nothing_to_make(
            manifest.tags,
            AlbumTally(ready, len(manifest.failed_parts()), lost, held),
            album_id=album.id.value,
        )

    def _source(self, request: StartRequest) -> BasedOn:
        """Return what the request is based on, named as it is now.

        Raises:
            ValueError: If there is no such album, or it has no such finished track.
            OSError: If its manifest cannot be read.
        """
        if request.based_on is None:
            return NO_SOURCE
        album = self._catalog.named(request.based_on)
        name = album.manifest.tags.name or album.manifest.tags.slug()
        number = request.based_on_track
        if number is None:
            return BasedOn(album.id.value, name)
        store = album.open()
        track = next((p for p in store.ready_parts() if p.index == number), None)
        if track is None:
            msg = f"{name} has no finished track {number}: music show lists its tracks"
            raise ValueError(msg)
        audio = store.write_target(number).with_name(track.identity)
        title = store.tags_of(audio).track_title(track.identity, number)
        if title == f"Track {number}":  # a stand-in, which names nothing
            logger.warning("music: track %d of %r has no title to record", number, name)
            title = ""
        return BasedOn(album.id.value, name, number, title)

    def _album(self, request: StartRequest, prompts: PromptSet) -> Album:
        """Return the album the request adds to, or bind the one it describes.

        Raises:
            ValueError: If the program it names does not exist, or its title is in use.
        """
        if request.program is not None:
            return self._catalog.named(request.program)
        clean_style, clean_vibe = self._tag_pair(request.style, request.vibe)
        return self._binder.bind(
            AlbumTags(style=clean_style, vibe=clean_vibe, name=request.name),
            PromptFingerprint.from_prompts(prompts.base, prompts.variations),
        )

    @staticmethod
    def _tag_pair(style: str | None, vibe: str | None) -> tuple[str, str]:
        """Return the ``(style, vibe)`` tags an album is stored under.

        A vibe with no usable text is stored as no vibe would be: the style
        stands in. A style with no usable text is stored as no style would be:
        the default stands in, so it can always stand in for the mood tag. The
        surfaces refuse such a style; this keeps a direct caller safe too.
        """
        usable = bool(VibeLabel(style or ""))
        clean_style = AlbumTags.canonical(style or "") if usable else _DEFAULT_STYLE
        clean_vibe = VibeLabel(vibe or "").value or VibeLabel(clean_style).value
        return clean_style, clean_vibe

    async def cancel(self, album_id: AlbumId) -> None:
        """Stop making the album's tracks; return once nothing writes them."""
        await self._creations.cancel(album_id)

    def forget(self, album_id: AlbumId) -> None:
        """Drop what is kept for an album the user has removed."""
        self._creations.forget(album_id)

    def making(self) -> frozenset[AlbumId]:
        """Return the albums a creation is writing into right now."""
        return self._creations.making()

    def held(self, album_id: AlbumId) -> int:
        """Return how many of the album's tracks creations are making now."""
        return self._creations.held(album_id)

    def unmade(self, album_id: AlbumId) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        return self._creations.unmade(album_id)

    def unrecorded(self, album_id: AlbumId) -> tuple[UnrecordedTrack, ...]:
        """Return the album's tracks whose outcome could not be written."""
        return self._creations.unrecorded(album_id)

    def shutdown(self) -> None:
        """Cancel every running creation: the daemon is stopping."""
        self._creations.shutdown()

"""The in-memory album catalog -- the index over manifests every query consults.

``Catalog`` is built once at startup from ``store.scan()`` and updated when an
album is minted or removed, and -- once it follows the folders on disk -- when
a file sync renames, adds or removes an album folder. It is the sole object
list, play, and switch consult, and the only place creation and playback meet.
An :class:`Album` is a manifest paired with its *opaque* directory locator --
never a live ``Path``;
the store dereferences the locator. Query resolution lives here: the catalog
owns the *queries* (``by_id``/``by_name``/``resume``/``newest``/``select``);
the album binder owns the mint *side-effect* (a domain object must not call
``store.create``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_tag_matches import AlbumTagMatches
from punt_vox.daemon.programs.catalog_rescan import AlbumHome, CatalogRescan

if TYPE_CHECKING:
    from collections.abc import Collection

    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.album_tags import PromptFingerprint, TagQuery
    from punt_vox.daemon.programs.catalog_rescan import AlbumFolders
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.selection import Selection
    from punt_vox.daemon.programs.store import PartStore, ProgramStore

__all__ = ["Album", "Catalog"]


@final
class Album:
    """One catalog entry: durable album metadata whose Parts are read live.

    An Album conflates nothing: its :attr:`manifest` snapshot carries only the
    *durable* metadata (id, tags, ``created``, fingerprint, format) established at
    creation and never mutated, while its Parts are a *disk read*. A creation
    grows the on-disk manifest after the catalog registers the album, so a
    frozen parts snapshot would go stale the instant a track is recorded.
    :meth:`read` and :meth:`ready_parts` therefore dereference the store live; the
    snapshot's own ``parts`` are never consulted for playback state.
    """

    __slots__ = ("_home", "_is_deleted", "_manifest")
    _manifest: AlbumManifest
    _home: AlbumHome
    _is_deleted: bool

    def __new__(
        cls, manifest: AlbumManifest, locator: str, store: ProgramStore
    ) -> Self:
        """Create an album."""
        self = super().__new__(cls)
        self._manifest = manifest
        self._home = AlbumHome(store, locator, manifest.id)
        self._is_deleted = False
        return self

    @property
    def manifest(self) -> AlbumManifest:
        """Return the album's *durable metadata* snapshot (never its live Parts).

        Read id, tags, ``created``, fingerprint, and format here; for Parts use
        :meth:`read` or :meth:`ready_parts`, which dereference the store live.
        """
        return self._manifest

    @property
    def locator(self) -> str:
        """Return the opaque directory locator (the store dereferences it)."""
        return self._home.locator

    @property
    def id(self) -> AlbumId:
        """Return the album's unique id."""
        return self._home.album_id

    def open(self) -> PartStore:
        """Return the album's folder as it is on disk now, wherever a sync moved it.

        Raises:
            AlbumNotFoundError: If no folder under the root holds this album.
            OSError: If a folder cannot be listed or its manifest read.
        """
        return self._home.open()

    def read(self) -> AlbumManifest:
        """Return the manifest read live from disk -- Parts are never snapshotted."""
        return self.open().manifest()

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's ready Parts, read live from the store."""
        return self.open().ready_parts()

    def delete(self) -> None:
        """Delete the album's folder wherever a sync has moved it.

        Raises:
            ValueError: If a sync kept moving the folder while it was deleted.
            OSError: If the root cannot be listed or the folder deleted.
        """
        self._home.delete()
        self._is_deleted = True

    @property
    def is_deleted(self) -> bool:
        """Return whether :meth:`delete` took the folder, so its absence is no fault."""
        return self._is_deleted

    def settle(self, folders: Collection[str]) -> bool:
        """Stay in, or move to, one of ``folders``; ``False`` if none can be home.

        Reads no manifest: a re-scan that could not read this album's manifest
        keeps it in its own folder, or in another named for its id.
        """
        return self._home.settle(folders)

    def move_to(self, locator: str) -> None:
        """Record that the album's folder is now ``locator`` (a sync renamed it).

        The catalog and every playing selection hold this one object, so the
        move reaches them all at once.
        """
        self._home.move_to(locator)

    def follow(self, scanned: Album) -> None:
        """Take the folder and metadata a re-scan found for this album.

        A sync that renames an album elsewhere changes its manifest's name and
        tags along with its folder, so the snapshot moves with the locator.
        """
        self._manifest = scanned.manifest
        self.move_to(scanned.locator)

    # The id alone is the identity: the folder an album lives in can move.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Album):
            return NotImplemented
        return self._home.album_id == other.id

    def __hash__(self) -> int:
        return hash((Album, self._home.album_id))

    def __repr__(self) -> str:
        return f"Album(id={self._home.album_id!s}, locator={self._home.locator!r})"


@final
class Catalog:
    """The in-memory index over album manifests -- every query goes through it."""

    __slots__ = ("_by_id", "_changes", "_rescan")
    _by_id: dict[AlbumId, Album]
    _rescan: CatalogRescan | None  # None until wired to the folders on disk
    _changes: ChangeSignal | None  # fires on add/remove; None until wired

    def __new__(cls, albums: tuple[Album, ...]) -> Self:
        """Create a catalog."""
        self = super().__new__(cls)
        self._by_id = {album.id: album for album in albums}
        self._changes = None
        self._rescan = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired after an album is added or removed."""
        self._changes = changes

    def follow(self, folders: AlbumFolders) -> None:
        """Track album folders a sync renames, adds or removes while the daemon runs.

        From here on every query first lists the folders with each manifest's
        stamp and, when that listing changed since the last look, re-scans, so
        an album is found by its id wherever its folder now is, with no
        restart. A folder whose manifest has not landed, or is torn, is looked
        at again when its manifest changes; a folder that never holds an album
        (a sync tool's marker) costs one re-scan, when it appears.
        """
        self._rescan = CatalogRescan(folders)

    def _refresh(self) -> None:
        """Bring the index in step with the folders on disk before a query."""
        if self._rescan is not None:
            index = self._rescan.reconciled(self._by_id)
            if index is not self._by_id:
                self._by_id = index
                self._notify_change()

    def holds(self, album: Album) -> bool:
        """Return whether ``album`` is the entry the catalog holds for its id.

        Reads no disk: a caller that already refreshed the catalog for this
        request asks whether an entry it took then is still current.
        """
        return self._by_id.get(album.id) is album

    def require(self, album_id: AlbumId) -> Album:
        """Return the album with ``album_id``.

        Raises:
            ValueError: If no album has the id.
        """
        if (album := self.by_id(album_id)) is None:
            raise ValueError(f"no album named {album_id.value!r}")
        return album

    def add(self, album: Album) -> None:
        """Register a freshly created album so it is queryable without a re-scan."""
        self._by_id[album.id] = album
        self._notify_change()

    def remove(self, album_id: AlbumId) -> None:
        """Drop the album with ``album_id`` from the index (idempotent on absence).

        The on-disk delete is the store's; this keeps the in-memory index in step
        so a removed album stops appearing in ``list`` and can never resolve for
        ``play``/``get`` afterward.
        """
        self._by_id.pop(album_id, None)
        self._notify_change()

    def _notify_change(self) -> None:
        """Fire the change signal so the scene re-projects with the new catalog."""
        if self._changes is not None:
            self._changes.emit()

    def mint_id(self) -> AlbumId:
        """Return a fresh id that no folder on disk has.

        Delegates to :meth:`AlbumId.mint` after a refresh, so an id a sync just
        brought in is never minted again.
        """
        self._refresh()
        return AlbumId.mint(self._by_id.keys())

    def taken_names(self) -> frozenset[str]:
        """Return every curated album name in use (for unique-name minting)."""
        self._refresh()
        return frozenset(
            album.manifest.tags.name
            for album in self._by_id.values()
            if album.manifest.tags.name is not None
        )

    def by_id(self, album_id: AlbumId) -> Album | None:
        """Return the album with ``album_id``, or ``None`` -- a direct id lookup.

        ``None`` is the documented "no such album" contract, not a parse failure.
        """
        self._refresh()
        return self._by_id.get(album_id)

    def by_name(self, name: str) -> Album | None:
        """Return the album named ``name`` (0 or 1 -- names are unique).

        ``None`` is the documented absence contract.
        """
        self._refresh()
        for album in self._by_id.values():
            if album.manifest.tags.name == name:
                return album
        return None

    def find(self, ref: str) -> Album | None:
        """Return the album ``ref`` names: by id first, then by name.

        ``None`` is the documented absence contract. A ``ref`` is only ever a key
        of this index, never a path.
        """
        ref = ref.strip()
        album_id = AlbumId.try_from(ref)
        by_id = None if album_id is None else self.by_id(album_id)
        return by_id or self.by_name(ref)

    def named(self, ref: str) -> Album:
        """Return the album ``ref`` names, by id or by name.

        Raises:
            ValueError: If there is none.
        """
        if (album := self.find(ref)) is None:
            raise ValueError(f"no album named {ref!r}")
        return album

    def albums(self) -> tuple[Album, ...]:
        """Return every album, newest ``created`` first."""
        self._refresh()
        return AlbumTagMatches(self._by_id.values()).albums

    def by_tags(self, query: TagQuery) -> tuple[Album, ...]:
        """Return every album matching ``query``, newest ``created`` first."""
        self._refresh()
        return AlbumTagMatches(self._by_id.values(), query).albums

    def newest(self, query: TagQuery) -> Album | None:
        """Return the most recent album matching ``query``, or ``None``.

        ``None`` is the documented "no match" contract -- the caller mints fresh.
        """
        self._refresh()
        return AlbumTagMatches(self._by_id.values(), query).newest()

    def resume(self, query: TagQuery, fingerprint: PromptFingerprint) -> Album | None:
        """Return the newest album matching ``query`` and sharing ``fingerprint``.

        A tag match with a *different* fingerprint is a miss, so the caller mints
        a fresh album rather than making tracks from a foreign prompt set into
        it. ``None`` is the documented "no album to resume" contract.
        """
        self._refresh()
        return AlbumTagMatches(self._by_id.values(), query).resume(fingerprint)

    def select(self, query: TagQuery) -> Selection:
        """Return a newest-first union of playable parts, skipping deleted albums."""
        self._refresh()
        return AlbumTagMatches(self._by_id.values(), query).select()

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

from punt_vox.voxd.programs.album_id import AlbumId
from punt_vox.voxd.programs.album_reservation import NameReservations
from punt_vox.voxd.programs.album_tag_matches import AlbumTagMatches
from punt_vox.voxd.programs.catalog_rescan import AlbumHome, CatalogRescan

if TYPE_CHECKING:
    from punt_vox.voxd.programs.album_manifest import AlbumManifest
    from punt_vox.voxd.programs.album_tags import PromptFingerprint, TagQuery
    from punt_vox.voxd.programs.catalog_rescan import AlbumFolders
    from punt_vox.voxd.programs.change_signal import ChangeSignal
    from punt_vox.voxd.programs.part import Part
    from punt_vox.voxd.programs.selection import Selection
    from punt_vox.voxd.programs.store import ProgramStore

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

    __slots__ = ("_home", "_manifest")
    _manifest: AlbumManifest
    _home: AlbumHome

    def __new__(
        cls, manifest: AlbumManifest, locator: str, store: ProgramStore
    ) -> Self:
        """Create an album."""
        self = super().__new__(cls)
        self._manifest = manifest
        self._home = AlbumHome(store, locator, manifest.id)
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

    def read(self) -> AlbumManifest:
        """Return the manifest read live from disk -- Parts are never snapshotted."""
        return self._home.open().manifest()

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's ready Parts, read live from the store."""
        return self._home.open().ready_parts()

    def move_to(self, locator: str) -> None:
        """Record that the album's folder is now ``locator`` (a sync renamed it).

        The catalog and every playing selection hold this one object, so the
        move reaches them all at once.
        """
        self._home.move_to(locator)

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
    """The in-memory index over album manifests -- the sole query surface."""

    __slots__ = ("_by_id", "_changes", "_rescan", "_reservations")
    _by_id: dict[AlbumId, Album]
    _rescan: CatalogRescan | None  # None until wired to the folders on disk
    # The single held-names authority both authoring paths consult: ``music new``
    # holds a curated name here across its generation await, and ``music on
    # --name`` unions these holds with the catalogued names when it mints, so
    # neither path can duplicate a name the other has claimed but not yet filed.
    _reservations: NameReservations
    _changes: ChangeSignal | None  # fires on add/remove; None until wired

    def __new__(cls, albums: tuple[Album, ...]) -> Self:
        """Create a catalog."""
        self = super().__new__(cls)
        self._by_id = {album.id: album for album in albums}
        self._reservations = NameReservations(self.taken_names)
        self._changes = None
        self._rescan = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired after each catalog mutation (``new`` / ``remove``)."""
        self._changes = changes

    def follow(self, folders: AlbumFolders) -> None:
        """Track album folders a sync renames, adds or removes while the daemon runs.

        From here on every query first checks the folder names and, when they
        differ from the folders the catalog holds, re-scans, so an album is
        found by its id wherever its folder now is, with no restart. A folder
        that never scans (no id, a corrupt manifest) costs one re-scan, after
        which its name is part of what the catalog has seen.
        """
        known = frozenset(album.locator for album in self._by_id.values())
        self._rescan = CatalogRescan(folders, known)

    def _refresh(self) -> None:
        """Bring the index in step with the folders on disk before a query."""
        if self._rescan is not None:
            index = self._rescan.reconciled(self._by_id)
            if index is not self._by_id:
                self._by_id = index
                self._notify_change()

    @property
    def reservations(self) -> NameReservations:
        """Return the shared curated-name reservation registry (``music new`` holds)."""
        return self._reservations

    def reserved_names(self) -> frozenset[str]:
        """Return every name in use: catalogued names union in-flight ``new`` holds.

        The mint-collision set ``music on --name`` auto-suffixes against, so a
        freshly bound album never takes a name a still-generating ``new`` holds.
        """
        return self.taken_names() | self._reservations.held_names()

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
        """Return a fresh id absent from the catalog (delegates to AlbumId.mint)."""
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

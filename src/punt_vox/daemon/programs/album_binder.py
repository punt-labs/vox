"""Resolve which album a script's tracks go into: a saved one, or a new one.

``AlbumBinder`` owns album *resolution* -- the one algorithm the daemon runs
before it starts a creation: a title resumes the album of that name, or, when another
album has that name, the one an earlier request for it made under the name plus a
number, or mints one, and is refused when the other album is full; otherwise the
newest album matching the ``(style, vibe)`` tags *and* the incoming prompt
fingerprint resumes, and a fingerprint mismatch mints a fresh album rather than
growing a foreign pool. It holds the one catalog and store the service holds, so
a mint it registers is visible to every later resolution.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, TagQuery
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_tags import PromptFingerprint
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.creation import Creations
    from punt_vox.daemon.programs.store import ProgramStore

__all__ = ["AlbumBinder"]

logger = logging.getLogger(__name__)


@final
class AlbumBinder:
    """Resolve the album to add to, minting a fresh one when none is safe."""

    __slots__ = ("_catalog", "_creations", "_store")
    _catalog: Catalog
    _store: ProgramStore
    _creations: Creations

    def __new__(
        cls, catalog: Catalog, store: ProgramStore, creations: Creations
    ) -> Self:
        """Create an album binder."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._store = store
        self._creations = creations
        return self

    def bind(self, tags: AlbumTags, fingerprint: PromptFingerprint) -> Album:
        """Resolve the album to bind: named resume, tag+fingerprint resume, or mint.

        Raises:
            ValueError: If the title belongs to a full album of other prompts, or to
                one that cannot be read or removed.
        """
        resumed = (
            self._catalog.resume(
                TagQuery(style=tags.style, vibe=tags.vibe), fingerprint
            )
            if tags.name is None
            else self._titled(tags.name, tags, fingerprint)
        )
        return resumed or self._mint(tags, fingerprint)

    # None: no album to resume, so the caller mints one.
    def _titled(
        self, title: str, tags: AlbumTags, fingerprint: PromptFingerprint
    ) -> Album | None:
        """Return the album to resume for ``title``.

        When the title belongs to an album of other prompts, an earlier request for
        it made an album named the title plus a number. That one is resumed, so a
        repeated request does not pay for its finished tracks again. An album that
        got no track gives its title up: it is removed.

        Raises:
            ValueError: If the title belongs to a full album of other prompts, or to
                one that cannot be read or removed.
        """
        holder = self._catalog.by_name(title)
        if holder is None or holder.manifest.prompt_fingerprint == fingerprint:
            return holder
        if numbered := self._numbered(title, tags, fingerprint):
            return numbered
        try:
            is_full = self._is_full(holder)
            if not is_full and self._is_empty(holder):
                self._remove(holder)
        except (AlbumNotFoundError, OSError, ValueError) as exc:
            logger.exception("music: album %s keeps the title %r", holder.id, title)
            msg = (
                f"the title {title!r} is in use by album {holder.id}, which cannot be"
                f" read or removed; run 'music remove {holder.id}', or give another"
                " title"
            )
            raise ValueError(msg) from exc
        if is_full:
            msg = (
                f"the title {title!r} is in use by an album made from other prompts;"
                " give another title"
            )
            raise ValueError(msg)
        return None

    def _remove(self, album: Album) -> None:
        """Delete ``album`` and what is kept for it.

        Raises:
            ValueError: If a sync kept moving the folder while it was deleted.
            OSError: If the folder cannot be deleted.
        """
        album.delete()
        self._catalog.remove(album.id)
        self._creations.forget(album.id)

    def _is_empty(self, album: Album) -> bool:
        """Return whether ``album`` has no track, and nothing that could be one.

        One being made will have tracks, and one with a track that could not be
        recorded has audio that is paid for. A track of the manifest that has not
        failed is a file that a sync may bring back. Any file beside the manifest
        may be the user's. When the manifest lists no track, another computer may be
        making the album in a synced folder, unless its tracks are unmade here.
        """
        if album.id in self._creations.making() or self._creations.unrecorded(album.id):
            return False
        store = album.open()
        manifest = store.manifest()
        if not (manifest.parts or self._creations.unmade(album.id)):
            return False
        folder = store.write_target(1).parent
        return len(manifest.failed_parts()) == len(manifest.parts) and all(
            path.name == "manifest.json" for path in folder.iterdir()
        )

    # None: no such album.
    def _numbered(
        self, title: str, tags: AlbumTags, fingerprint: PromptFingerprint
    ) -> Album | None:
        """Return the newest album made for ``title`` from these prompts and tags."""
        query = TagQuery(style=tags.style, vibe=tags.vibe)
        for album in self._catalog.by_tags(query):
            manifest = album.manifest
            if (
                manifest.prompt_fingerprint == fingerprint
                and manifest.tags.is_numbered_after(title)
            ):
                return album
        return None

    def _is_full(self, album: Album) -> bool:
        """Return whether ``album`` already holds a full pool for its format.

        A partly made album of other prompts leaves room for a new one, under the
        title and a number, so that the prompts of two scripts never mix.
        """
        ready = self._store.open(album.locator).ready_parts()
        return len(ready) >= album.manifest.format.pool_size

    def _mint(self, wanted: AlbumTags, fingerprint: PromptFingerprint) -> Album:
        """Create a fresh album, register it, suffixing around taken names."""
        taken = self._catalog.taken_names()
        tags = wanted.made_unique(taken)
        draft = ManifestDraft(
            album_id=self._catalog.mint_id(),
            tags=tags,
            fingerprint=fingerprint,
            taken_names=taken,
        )
        store = self._store.create(draft)
        album = Album(store.manifest(), draft.locator, self._store)
        self._catalog.add(album)
        return album

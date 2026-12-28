"""Resolve which album a turn-on binds: named resume, tag+fingerprint resume, or mint.

``AlbumBinder`` owns album *resolution* -- the one algorithm the daemon runs
before it seeds a Program: a ``--name`` resumes the named album, or, when another
album has that name, the one an earlier request for it made under the name plus a
number, or mints one; otherwise the newest album matching the
``(style, vibe)`` tags *and* the incoming prompt fingerprint resumes, and a
fingerprint mismatch mints a fresh album rather than growing a foreign pool. It
holds the one catalog and store the service holds, so a mint it registers is
visible to every later resolution.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, TagQuery
from punt_vox.daemon.programs.catalog import Album

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_tags import PromptFingerprint
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.store import ProgramStore

__all__ = ["AlbumBinder"]


@final
class AlbumBinder:
    """Resolve the album a turn-on binds, minting a fresh one when none is safe."""

    __slots__ = ("_catalog", "_store")
    _catalog: Catalog
    _store: ProgramStore

    def __new__(cls, catalog: Catalog, store: ProgramStore) -> Self:
        """Create an album binder."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._store = store
        return self

    def bind(self, tags: AlbumTags, fingerprint: PromptFingerprint) -> Album:
        """Resolve the album to bind: named resume, tag+fingerprint resume, or mint."""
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
        repeated request does not pay for its finished tracks again.
        """
        holder = self._catalog.by_name(title)
        if holder is None or holder.manifest.prompt_fingerprint == fingerprint:
            return holder
        numbered = self._numbered(title, tags, fingerprint)
        return numbered or (holder if self._is_full(holder) else None)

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

        A named resume makes the album's missing tracks from the *incoming*
        prompt set. Making a partly-made album's remaining tracks from a prompt
        set other than the one that authored it would mix two identities in one
        album, so a partial album resumes only when the incoming fingerprint
        matches its own. A full album makes nothing more, so any prompt set is
        safe.
        """
        ready = self._store.open(album.locator).ready_parts()
        return len(ready) >= album.manifest.format.pool_size

    def _mint(self, wanted: AlbumTags, fingerprint: PromptFingerprint) -> Album:
        """Create a fresh album, register it, suffixing around reserved names."""
        taken = self._catalog.reserved_names()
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

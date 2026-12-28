"""Resolve which album a turn-on binds: named resume, tag+fingerprint resume, or mint.

``AlbumBinder`` owns album *resolution* -- the one algorithm the daemon runs
before it seeds a Program: a ``--name`` resumes the named album (or mints an
auto-suffixed one on a fresh name); otherwise the newest album matching the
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
from punt_vox.daemon.programs.plain_album import PLAIN_REFUSAL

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
        """Resolve the album to bind: named resume, tag+fingerprint resume, or mint.

        Raises:
            ValueError: If the name is a plain album's, which vox never adds to.
        """
        if tags.name is not None:
            existing = self._catalog.by_name(tags.name)
            if existing is not None and existing.is_plain:
                raise ValueError(f"cannot add tracks to {tags.name!r}: {PLAIN_REFUSAL}")
            if existing is not None and self._safe_to_resume(existing, fingerprint):
                return existing
            return self._mint(tags, fingerprint)
        resumed = self._catalog.resume(
            TagQuery(style=tags.style, vibe=tags.vibe), fingerprint
        )
        if resumed is not None:
            return resumed
        return self._mint(tags, fingerprint)

    def _safe_to_resume(self, album: Album, fingerprint: PromptFingerprint) -> bool:
        """Return whether resuming ``album`` cannot blend two prompt sets in one album.

        A named resume makes the album's missing tracks from the *incoming*
        prompt set. Making a partly-made album's remaining tracks from a prompt
        set other than the one that authored it would mix two identities in one
        album, so a partial album resumes only when the incoming fingerprint
        matches its own. A full album makes nothing more, so any prompt set is
        safe. On a mismatch the caller mints a fresh, auto-suffixed album instead.
        """
        if album.manifest.prompt_fingerprint == fingerprint:
            return True
        return self._is_full(album)

    def _is_full(self, album: Album) -> bool:
        """Return whether ``album`` already holds a full pool for its format."""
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

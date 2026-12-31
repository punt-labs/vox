"""Shared factory fixtures for the music-player tests: Albums and ProgramStatus.

Exposed as fixtures (not module imports) so mypy names this ``conftest`` once --
the repo's tests reach shared builders through fixtures, never ``from ...conftest
import`` (which would give the file two module names under the ``tests`` layout).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.audio_tags import AudioTags
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.part import Part, PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.store import PartStore, ProgramStore

_FINGERPRINT = PromptFingerprint.from_prompts("base", ())
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def album_of() -> Callable[..., Album]:
    """Return the Album factory: ``album_of()(id, name=..., tracks=...)``."""
    return make_album


@pytest.fixture
def playing_of() -> Callable[[Album, int, int], ProgramStatus]:
    """Return the factory for the radio status of an album playing a track."""
    return playing_status


@pytest.fixture
def radio_of() -> Callable[[int, int], ProgramStatus]:
    """Return the factory for a multi-album radio status naming no single album."""
    return radio_status


def make_album(
    album_id: str,
    *,
    name: str | None = None,
    tracks: int = 3,
    on_disk: int | None = None,
    fails_with: Exception | None = None,
) -> Album:
    """Build a real catalog Album with a locator, a snapshot, and live Parts.

    ``tracks`` sizes the creation-time manifest snapshot; ``on_disk`` sizes what a
    live read returns, defaulting to ``tracks``. They differ in
    life -- the background fill grows the on-disk set long after the snapshot is
    frozen -- so a test that cares about the *live* count sets them apart.

    ``fails_with`` makes the live read raise instead: a ``LookupError`` is the
    store's deleted-album contract, anything else is a real fault.
    """
    manifest = AlbumManifest(
        ManifestDraft(
            album_id=AlbumId(album_id),
            fmt=Format.PLAYLIST,
            tags=AlbumTags(style="techno", vibe="ambient", name=name),
            fingerprint=_FINGERPRINT,
            parts=_entries(tracks),
        ),
        _EPOCH,
    )
    locator = f"{manifest.tags.slug()}-{manifest.id.value}"
    ready = tracks if on_disk is None else on_disk
    return Album(manifest, locator, _CountingStore(manifest, ready, fails_with))


def _entries(count: int) -> tuple[PartEntry, ...]:
    """Return ``count`` finished parts with no recorded length, as most have none."""
    return tuple(
        PartEntry(index=i, file=f"{i:03d}.mp3", status=PartStatus.READY)
        for i in range(1, count + 1)
    )


def playing_status(album: Album, index: int, of: int) -> ProgramStatus:
    """Return the radio status of ``album`` playing track ``index`` of ``of``."""
    name, now = ProgramName(album.locator), NowPlaying(index=index, of=of)
    return replace(ProgramStatus.radio(name, now), has_next=index < of)


def radio_status(index: int, of: int) -> ProgramStatus:
    """Return a multi-album radio status whose handle names no single album."""
    status = ProgramStatus.radio(ProgramName("radio"), NowPlaying(index=index, of=of))
    return replace(status, has_next=index < of)


class _CountingStore(ProgramStore):
    """A ProgramStore whose one album answers ``ready_parts`` with a fixed count."""

    __slots__ = ("_fails_with", "_manifest", "_ready")

    def __init__(
        self, manifest: AlbumManifest, ready: int, fails_with: Exception | None
    ) -> None:
        self._manifest = manifest
        self._ready = ready
        self._fails_with = fails_with

    def scan(self) -> tuple[Album, ...]:
        return ()

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        return {}

    def open(self, directory: str) -> PartStore:
        _ = directory
        if self._fails_with is not None:
            raise self._fails_with
        return _CountingPartStore(self._manifest, self._ready)

    def create(self, draft: ManifestDraft) -> PartStore:
        raise NotImplementedError

    def delete(self, directory: str) -> None:
        return None


class _CountingPartStore(PartStore):
    """One album's Parts, live: ``ready`` of them, indexed from one."""

    __slots__ = ("_manifest", "_ready")

    def __init__(self, manifest: AlbumManifest, ready: int) -> None:
        self._manifest = manifest
        self._ready = ready

    def ready_parts(self) -> tuple[Part, ...]:
        return tuple(Part(f"part-{i}", i) for i in range(1, self._ready + 1))

    def next_index(self) -> int:
        return self._ready + 1

    def write_target(self, index: int) -> Path:
        return Path("/nonexistent/album") / f"{index:03d}.mp3"

    def tags_of(self, audio: Path) -> AudioTags:
        return AudioTags()

    def length_of(self, audio: Path) -> int | None:
        return None

    def record(self, entry: PartEntry) -> None:
        raise NotImplementedError

    def manifest(self) -> AlbumManifest:
        snapshot = self._manifest
        return AlbumManifest(
            ManifestDraft(
                album_id=snapshot.id,
                fmt=Format.PLAYLIST,
                tags=snapshot.tags,
                fingerprint=_FINGERPRINT,
                parts=(
                    snapshot.parts
                    if len(snapshot.parts) == self._ready
                    else _entries(self._ready)
                ),
            ),
            _EPOCH,
        )

    def prepare(self) -> None:
        return None

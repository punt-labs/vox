"""Shared fixtures and in-memory doubles for the audio-programs domain tests.

Three ``PlaybackPolicy`` fakes cover the branches a rotation cares about: one
that avoids an immediate repeat (stands in for the real ``RotatePolicy``), one
that always returns a named Part, and one that signals ``COMPLETE``. The
persistence doubles model the catalog-era store: ``scan``/``open(directory)``/
``create(draft)`` over an in-memory dict keyed by the album's ``<slug>-<id>``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from typing import Self, final

import pytest

from punt_vox.core.types.programs import Format, Reason
from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs import (
    COMPLETE,
    Advance,
    AdvanceResult,
    Part,
)
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.producer import PartSpec, Producer
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError
from punt_vox.daemon.wire_text import SafeText

_EPOCH = datetime(2026, 7, 8, 2, 0, 0, tzinfo=UTC)
_FINGERPRINT = PromptFingerprint("deadbeef")


@final
class AvoidRepeatPolicy:
    """Return the first pool Part that is not currently playing (anti-repeat)."""

    def next_part(self, pool: tuple[Part, ...], playing: Part | None) -> AdvanceResult:
        for part in pool:
            if part != playing:
                return Advance(part)
        return Advance(pool[0])


@final
@dataclass(frozen=True, slots=True)
class FixedPolicy:
    """Always return the same Part -- lets a test pin ``rotate``'s successor."""

    target: Part

    def next_part(self, pool: tuple[Part, ...], playing: Part | None) -> AdvanceResult:
        return Advance(self.target)


@final
class CompletePolicy:
    """Signal end-of-list -- unreachable for a playlist, so ``rotate`` asserts."""

    def next_part(self, pool: tuple[Part, ...], playing: Part | None) -> AdvanceResult:
        return COMPLETE


@final
class FakeSleeper:
    """A no-op Sleeper -- backoff is instant so retry paths run in microseconds."""

    __slots__ = ("sleeps",)
    sleeps: list[float]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sleeps = []
        return self

    async def sleep(self, seconds: float) -> None:
        # Yield to the event loop (like a real sleep) so a backoff never starves
        # a co-running task, then return instantly -- tests never really wait.
        await asyncio.sleep(0)
        self.sleeps.append(seconds)


@final
@dataclass(frozen=True, slots=True)
class GrowingShelf:
    """An album whose finished parts a test appends to, as a creation would."""

    locator: str
    parts: list[Part]

    @property
    def album(self) -> str:
        return self.locator

    def ready_parts(self) -> tuple[Part, ...]:
        return tuple(self.parts)

    @property
    def fault(self) -> str | None:
        return None


@pytest.fixture
def rotating() -> SelectionPlayback:
    """Return playback over a full twelve-part album, at its first part."""
    shelf = GrowingShelf("album", [make_part(i) for i in range(1, 13)])
    return SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())


def make_part(index: int) -> Part:
    """Build a Part whose identity is derived from its 1-based index."""
    return Part(f"id{index:03d}", index)


def make_pool(*indices: int) -> frozenset[Part]:
    """Build a pool of Parts from a series of 1-based indices."""
    return frozenset(make_part(i) for i in indices)


@pytest.fixture
def mk() -> Callable[[int], Part]:
    """Return the Part factory."""
    return make_part


@pytest.fixture
def pool_of() -> Callable[..., frozenset[Part]]:
    """Return the pool factory."""
    return make_pool


@pytest.fixture
def policy() -> AvoidRepeatPolicy:
    """Return the default anti-repeat playback policy."""
    return AvoidRepeatPolicy()


@pytest.fixture
def reason() -> Reason:
    """Return a reusable diagnostic reason."""
    return Reason("boom")


@pytest.fixture
def sleeper() -> FakeSleeper:
    """Return a no-op Sleeper so backoff paths run instantly."""
    return FakeSleeper()


# ---------------------------------------------------------------------------
# Album/manifest factories (the catalog-era schema: id + tags + created + fp).
# ---------------------------------------------------------------------------


def ready_entry(index: int, duration_ms: int = 120_000) -> PartEntry:
    """Build a ready manifest entry addressing ``NNN.mp3`` at ``index``."""
    return PartEntry(
        index=index,
        file=f"{index:03d}.mp3",
        status=PartStatus.READY,
        duration_ms=duration_ms,
    )


def make_manifest(
    *indices: int,
    style: str = "techno",
    vibe: str = "ambient",
    name: str | None = None,
    album_id: str = "a3f1c9",
    fingerprint: PromptFingerprint = _FINGERPRINT,
    created: datetime = _EPOCH,
) -> AlbumManifest:
    """Build a playlist manifest with ready Parts at ``indices``."""
    return AlbumManifest(
        ManifestDraft(
            album_id=AlbumId(album_id),
            fmt=Format.PLAYLIST,
            tags=AlbumTags(style=style, vibe=vibe, name=name),
            fingerprint=fingerprint,
            parts=tuple(ready_entry(i) for i in indices),
        ),
        created,
    )


def locator_of(manifest: AlbumManifest) -> str:
    """Return the ``<slug>-<id>`` locator a store would give this manifest."""
    return f"{manifest.tags.slug()}-{manifest.id.value}"


@final
class InMemoryPartStore:
    """A dict-backed PartStore: holds one album's manifest in memory."""

    __slots__ = ("_manifest",)
    _manifest: AlbumManifest

    def __new__(cls, manifest: AlbumManifest) -> Self:
        self = super().__new__(cls)
        self._manifest = manifest
        return self

    def ready_parts(self) -> tuple[Part, ...]:
        return self._manifest.ready_parts()

    def next_index(self) -> int:
        return self._manifest.next_index()

    def write_target(self, index: int) -> Path:
        # Synthetic path -- a faked Producer never writes it.
        return Path(f"{index:03d}.mp3")

    def record(self, entry: PartEntry) -> None:
        self._manifest = self._manifest.with_part(entry)

    def manifest(self) -> AlbumManifest:
        return self._manifest

    def prepare(self) -> None:
        return None


@final
class InMemoryProgramStore:
    """A dict-backed ProgramStore keyed by the album's ``<slug>-<id>`` locator."""

    __slots__ = ("_stores",)
    _stores: dict[str, InMemoryPartStore]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._stores = {}
        return self

    def preload(self, manifest: AlbumManifest) -> None:
        """Seed a pre-existing album (as ``scan`` would surface it at startup)."""
        self._stores[locator_of(manifest)] = InMemoryPartStore(manifest)

    def scan(self) -> tuple[Album, ...]:
        return tuple(
            Album(store.manifest(), locator, self)
            for locator, store in sorted(self._stores.items())
        )

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        # Every held album has a manifest; one stamp serves, as nothing syncs.
        return dict.fromkeys(self._stores, (0, 0, 0))

    def open(self, directory: str) -> InMemoryPartStore:
        store = self._stores.get(directory)
        if store is None:
            msg = f"no saved album at directory {directory!r}"
            raise AlbumNotFoundError(msg)
        return store

    def create(self, draft: ManifestDraft) -> InMemoryPartStore:
        store = InMemoryPartStore(draft.stamped(datetime.now(UTC)))
        self._stores[draft.locator] = store
        return store

    def delete(self, directory: str) -> None:
        # Idempotent, matching the ProgramStore contract: deleting an
        # already-missing album is a no-op, not an error, so a caller can forget
        # its catalog entry without a stale directory leaving a ghost id.
        self._stores.pop(directory, None)


@final
class FlakyProgramStore:
    """An in-memory store whose ``open`` raises ``failure`` while it is set.

    Models a manifest that cannot be read for a while -- a permission change,
    a file mid-replace -- and then reads again.
    """

    __slots__ = ("_inner", "failure")
    _inner: InMemoryProgramStore
    # None means reads succeed; set it to make every open raise.
    failure: Exception | None

    def __new__(cls, *manifests: AlbumManifest) -> Self:
        self = super().__new__(cls)
        self._inner = InMemoryProgramStore()
        for manifest in manifests:
            self._inner.preload(manifest)
        self.failure = None
        return self

    def scan(self) -> tuple[Album, ...]:
        return tuple(
            Album(album.manifest, album.locator, self) for album in self._inner.scan()
        )

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        return self._inner.manifest_stamps()

    def open(self, directory: str) -> InMemoryPartStore:
        if self.failure is not None:
            raise self.failure
        return self._inner.open(directory)

    def create(self, draft: ManifestDraft) -> InMemoryPartStore:
        return self._inner.create(draft)

    def delete(self, directory: str) -> None:
        self._inner.delete(directory)


@pytest.fixture
def program_store() -> InMemoryProgramStore:
    """Return an empty in-memory program store."""
    return InMemoryProgramStore()


@pytest.fixture
def manifest_of() -> Callable[..., AlbumManifest]:
    """Return the playlist-manifest factory."""
    return make_manifest


@pytest.fixture
def entry_of() -> Callable[..., PartEntry]:
    """Return the ready-entry factory."""
    return ready_entry


# ---------------------------------------------------------------------------
# Daemon-orchestration doubles -- a filesystem-backed service for service tests.
# ---------------------------------------------------------------------------


@final
class QuietProducer:
    """Write a byte to the target and return a ready Part (records each call)."""

    __slots__ = ("calls",)
    calls: list[int]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.calls = []
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        self.calls.append(spec.index)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"audio")
        return Part(target.name, spec.index)


def make_service(root: Path, creations: Creations | None = None) -> ProgramService:
    """Build a ProgramService over a real filesystem store rooted at ``root``.

    ``creations`` defaults to a registry over a :class:`QuietProducer`; a test
    that must await or cancel the creations it starts passes its own. The mpv
    engine is built but never run in these tests (its ``run`` is not
    started), so no real mpv is spawned; the socket path is a scratch locator.
    """
    sleeper = FakeSleeper()
    return ProgramService(
        creations or make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        sleeper,
        MpvEngine(root / "mpv.sock", sleeper),
    )


def make_creations(producer: Producer) -> Creations:
    """Build a Creations registry at the default three parts at once."""
    settings = DaemonSettings()
    return Creations(
        producer, FakeSleeper(), lambda: settings.parts_at_once, SafeText.scrub
    )


def seed_album(
    root: Path,
    *indices: int,
    style: str = "techno",
    vibe: str = "ambient",
    name: str | None = None,
    album_id: str = "a3f1c9",
    fingerprint: PromptFingerprint = _FINGERPRINT,
) -> str:
    """Create a saved album on disk and return its locator (``<slug>-<id>``)."""
    draft = ManifestDraft(
        album_id=AlbumId(album_id),
        tags=AlbumTags(style=style, vibe=vibe, name=name),
        fingerprint=fingerprint,
        parts=tuple(ready_entry(i) for i in indices),
    )
    store = FilesystemProgramStore(root).create(draft)
    for i in indices:
        store.write_target(i).write_bytes(b"audio")
    return draft.locator


def run_beside_a_pipe(work: Callable[[], None], pipe: Path) -> None:
    """Run *work* on a thread, and fail if it waits for a writer on *pipe*.

    The daemon opens files on its event loop, where a blocked open stops everything,
    an asyncio timeout included, so only another thread can see it.
    """
    thread = Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout=20)
    if thread.is_alive():
        # A writer lets the stuck open return, so the thread ends.
        with contextlib.suppress(OSError):
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        thread.join(timeout=20)
        pytest.fail(f"opening the pipe blocked; thread left: {thread.is_alive()}")

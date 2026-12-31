"""What the player shows of a real album on disk, from its making on."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest
from _audio_files import JPEG, SilentProducer, write_audio

from punt_vox.core.paths import user_state_dir
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.music_player.parts_refresh import PartsRefresher
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.audio_tags import AudioTags
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.creation import AlbumRequest
from punt_vox.daemon.programs.creation.part_attempts import PartAttempts
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mp3_file import read_tags
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.sleeper import RealSleeper

if TYPE_CHECKING:
    from pathlib import Path


def _album(root: Path) -> Album:
    """Return an empty album saved under ``root``."""
    draft = ManifestDraft(
        album_id=AlbumId("a3f1c9"),
        tags=AlbumTags(style="synthwave", vibe="night", name="Night Drive"),
        fingerprint=PromptFingerprint.from_prompts("p", ()),
    )
    store = FilesystemProgramStore(root)
    return Album(store.create(draft).manifest(), draft.locator, store)


def _refresher(album: Album) -> PartsRefresher:
    return PartsRefresher(lambda: (album,), lambda: None)


async def test_a_new_album_shows_what_its_prompts_said(tmp_path: Path) -> None:
    album = _album(tmp_path)
    prompts = PromptSet.from_agent(
        "polished production",
        [
            "outrun driver at 118 BPM in A minor, gated snare",
            *["reel, fiddle lead"] * 11,
        ],
    )
    store = album.open()
    attempts = PartAttempts(SilentProducer(2_000), RealSleeper(), store, str)
    for spec in AlbumRequest(store, album.manifest.tags, prompts).specs_for((1, 2, 3)):
        assert await attempts.make(spec) is None

    refresher = _refresher(album)
    await refresher.refresh()
    refresher.close()

    shown = refresher.details(album.id).tracks
    assert [(track.title, track.tempo_and_key) for track in shown] == [
        ("Outrun Driver", "118 BPM, A minor"),
        ("Reel", ""),
        ("Reel 2", ""),
    ]
    assert [track.duration_ms for track in shown] == [
        pytest.approx(2_000, abs=60) for _ in shown
    ]


async def test_the_files_are_read_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = _album(tmp_path)
    store = album.open()
    write_audio(store.write_target(1), title="Reel", pictures=(JPEG,))
    store.record(PartEntry(1, "001.mp3", PartStatus.READY))
    readers: list[threading.Thread] = []

    def spy(path: Path) -> AudioTags:
        readers.append(threading.current_thread())
        return read_tags(path)

    module = "punt_vox.daemon.music_player.track_reader"
    monkeypatch.setattr(f"{module}.read_tags", spy)
    refresher = _refresher(album)
    await refresher.refresh()
    refresher.close()

    assert len(readers) == 1
    assert readers[0] is not threading.current_thread()
    cover = refresher.details(album.id).cover_of(1)
    assert cover is not None
    assert cover.parent == user_state_dir() / "cache" / "covers"
    assert cover.read_bytes() == JPEG


async def test_a_deleted_album_keeps_its_details(tmp_path: Path) -> None:
    album = _album(tmp_path)
    store = album.open()
    write_audio(store.write_target(1), title="Reel")
    store.record(PartEntry(1, "001.mp3", PartStatus.READY))
    refresher = _refresher(album)
    await refresher.refresh()
    album.delete()
    await refresher.refresh()
    refresher.close()
    assert [track.title for track in refresher.details(album.id).tracks] == ["Reel"]


def test_an_unread_album_has_no_details(tmp_path: Path) -> None:
    refresher = _refresher(_album(tmp_path))
    details = refresher.details(AlbumId("aa11bb"))
    assert (details.tracks, details.cover_of(1)) == ((), None)

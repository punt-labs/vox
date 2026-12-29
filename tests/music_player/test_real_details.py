"""The window shows what the audio files of the playing album say."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, cast, final

import pytest
from _audio_files import JPEG, write_audio

from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

from .conftest import playing_status
from .lux_text import shown

if TYPE_CHECKING:
    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.music_player.ports import (
        PlayerService,
        ScenePublisher,
        SceneWithLook,
    )

type _Element = dict[str, object]


@final
class _Playing:
    """A service that plays one track of one album."""

    def __init__(self, album: Album, index: int) -> None:
        self._album = album
        self._index = index

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        assert user_pause_only
        return playing_status(self._album, self._index, 2)

    def catalog_albums(self) -> tuple[Album, ...]:
        return (self._album,)


@final
class _Window:
    """A window nobody looks at, which keeps the last scene it was sent."""

    is_watched = False

    def __init__(self) -> None:
        self.read = asyncio.Event()
        self.elements: list[_Element] = []

    def submit(self, scene: SceneWithLook) -> None:
        if self.elements:  # the first scene is drawn before the files are read
            self.read.set()
        self.elements = list(self._flat(scene(WindowLook()).elements))

    def _flat(self, elements: object) -> list[_Element]:
        found: list[_Element] = []
        for element in cast("list[_Element]", elements):
            tabs = cast("list[_Element]", element.get("tabs", []))
            found.append(element)
            for owner in (element, *tabs):
                found += self._flat(owner.get("children", []))
        return found

    def one(self, prefix: str) -> _Element:
        return next(e for e in self.elements if str(e.get("id")).startswith(prefix))

    @property
    def cover(self) -> bytes | None:
        paths = [e["path"] for e in self.elements if e.get("id") == "music.cover"]
        return Path(str(paths[0])).read_bytes() if paths else None


async def _shown(root: Path, index: int, *pictures: bytes) -> _Window:
    """Return the window once the two tagged tracks of an album have been read."""
    draft = ManifestDraft(
        album_id=AlbumId("a3f1c9"),
        tags=AlbumTags(style="synthwave", vibe="night", name="Night Drive"),
        fingerprint=PromptFingerprint.from_prompts("p", ()),
    )
    programs = FilesystemProgramStore(root)
    store = programs.create(draft)
    write_audio(
        store.write_target(1), title="Outrun Driver", bpm="118", key="Am", pictures=()
    )
    write_audio(
        store.write_target(2), title="Dreamwave", bpm="100", key="C", pictures=pictures
    )
    for number in (1, 2):
        part = PartEntry(
            number, f"00{number}.mp3", PartStatus.READY, duration_ms=195_000
        )
        store.record(part)
    album = Album(store.manifest(), draft.locator, programs)
    window = _Window()
    player = MusicPlayer(
        cast("PlayerService", _Playing(album, index)), cast("ScenePublisher", window)
    )
    player.notify_changed()
    async with asyncio.timeout(10):
        await window.read.wait()
    player.close()
    return window


async def test_the_tracks_have_the_names_their_files_give(tmp_path: Path) -> None:
    window = await _shown(tmp_path, 2)

    assert window.one("music.now.album")["content"] == "### Dreamwave"
    assert [
        [shown(row[0]), *row[1:3]]
        for row in cast("list[list[object]]", window.one("music.playing")["rows"])
    ] == [
        ["1", "Outrun Driver", "118 BPM, A minor"],
        ["2", "Dreamwave", "100 BPM, C major"],
    ]


@pytest.mark.parametrize("index", [1, 2])
async def test_the_cover_comes_from_the_track_or_else_its_album(
    tmp_path: Path, index: int
) -> None:
    window = await _shown(tmp_path, index, JPEG)

    assert window.cover == JPEG


async def test_an_album_without_a_cover_shows_none(tmp_path: Path) -> None:
    window = await _shown(tmp_path, 1)

    assert window.cover is None

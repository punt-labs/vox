"""An album whose folder is renamed, deleted or locked while its tracks are made."""

from __future__ import annotations

import asyncio
import gc
import logging
import shutil
import tempfile
from threading import Event
from typing import TYPE_CHECKING, Self, final
from unittest.mock import MagicMock

import pytest
from _waiting import until

from punt_vox.daemon.programs.music_producer import LengthPolicy, MusicProducer
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.providers.elevenlabs_music import ElevenLabsMusicProvider
from punt_vox.daemon.providers.provider_faults import ProviderTransportError

from .daemon import running

if TYPE_CHECKING:
    from pathlib import Path

    from .daemon import MusicDaemon

type _Asked = asyncio.Task[dict[str, object]]

_TRACKS = [f"{index:03d}.mp3" for index in range(1, 13)]


@final
class _Provider:
    """The real producer over an SDK that answers ``at_once``, then waits.

    Later requests are answered when the test sets ``answer``.
    """

    __slots__ = ("_at_once", "answer", "audio", "fault", "paid", "producer")
    _at_once: int
    answer: Event
    audio: list[bytes]
    fault: Exception | None  # None: a request is answered with audio
    paid: list[str]
    producer: MusicProducer

    def __new__(cls, *, at_once: int = 1) -> Self:
        self = super().__new__(cls)
        self._at_once = at_once
        self.answer = Event()
        self.audio = [b"audio"]
        self.fault = None
        self.paid = []
        sdk = MagicMock()
        sdk.music.stream.side_effect = self._stream
        provider = ElevenLabsMusicProvider(client=sdk)
        self.producer = MusicProducer(provider, LengthPolicy())
        return self

    def _stream(self, *, prompt: str, **_request: object) -> list[bytes]:
        self.paid.append(prompt)
        if len(self.paid) > self._at_once:
            self.answer.wait(timeout=60)
        if self.fault is not None:
            raise self.fault
        return self.audio


async def _one_made(daemon: MusicDaemon, provider: _Provider, root: Path) -> Path:
    """Start an album; return its folder once one track is in and three are asked."""
    await daemon.create("techno")
    (folder,) = root.iterdir()
    await until(lambda: any(folder.glob("0*.mp3")) and len(provider.paid) == 4)
    return folder


async def _ended(daemon: MusicDaemon) -> None:
    await until(lambda: not daemon.service.creator.making())


def _mp3s(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("*.mp3"))


async def test_every_paid_track_lands_in_the_renamed_folder(tmp_path: Path) -> None:
    provider = _Provider()
    async with running(tmp_path, provider.producer) as daemon:
        folder = await _one_made(daemon, provider, tmp_path)
        renamed = folder.rename(tmp_path / "Renamed")
        (row,) = (await daemon.listed()).values()
        assert row["making"]
        await daemon.create("techno")  # what is being made is not asked for again
        provider.answer.set()
        await _ended(daemon)
        assert (_mp3s(renamed), len(provider.paid)) == (_TRACKS, 12)
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unrecorded"]) == (12, [])
        await daemon.create("techno")
        assert len(provider.paid) == 12
        assert [path.name for path in tmp_path.iterdir()] == ["Renamed"]


async def test_nothing_more_is_asked_for_an_album_that_is_gone(tmp_path: Path) -> None:
    provider = _Provider()
    async with running(tmp_path, provider.producer) as daemon:
        folder = await _one_made(daemon, provider, tmp_path)
        shutil.rmtree(folder)
        provider.answer.set()
        await _ended(daemon)
        assert (len(provider.paid), list(tmp_path.iterdir())) == (4, [])


async def test_a_paid_track_that_cannot_be_saved_is_listed_and_saved_later(
    tmp_path: Path,
) -> None:
    provider = _Provider()
    async with running(tmp_path, provider.producer) as daemon:
        folder = await _one_made(daemon, provider, tmp_path)
        folder.chmod(0o555)
        try:
            provider.answer.set()
            await _ended(daemon)
            (row,) = (await daemon.listed()).values()
        finally:
            folder.chmod(0o755)
        assert (row["ready"], len(_mp3s(folder)), len(provider.paid)) == (1, 1, 12)
        lost = row["unrecorded"]
        assert isinstance(lost, list)
        assert len(lost) == 11
        assert "track 12 was made but not recorded: " in lost[-1]
        assert "Permission denied" in lost[-1]

        await daemon.create("techno")
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unrecorded"]) == (12, [])
        assert (_mp3s(folder), len(provider.paid)) == (_TRACKS, 12)
        assert {path.read_bytes()[-5:] for path in folder.glob("*.mp3")} == {b"audio"}


async def test_a_renamed_folder_whose_manifest_is_half_there_loses_no_track(
    tmp_path: Path,
) -> None:
    provider = _Provider()
    async with running(tmp_path, provider.producer) as daemon:
        folder = await _one_made(daemon, provider, tmp_path)
        whole = (folder / "manifest.json").read_text()
        renamed = folder.rename(tmp_path / f"New-{folder.name}")
        (renamed / "manifest.json").write_text(whole[:20])
        provider.answer.set()
        await _ended(daemon)
        assert len(provider.paid) == 12
        (renamed / "manifest.json").write_text(whole)
        await daemon.create("techno")
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unrecorded"]) == (12, [])
        assert (_mp3s(renamed), len(provider.paid)) == (_TRACKS, 12)


async def _eleven_kept(daemon: MusicDaemon, provider: _Provider, root: Path) -> Path:
    """Make an album in a locked folder, so eleven paid tracks wait to be saved."""
    folder = await _one_made(daemon, provider, root)
    folder.chmod(0o555)
    provider.answer.set()
    await _ended(daemon)
    return folder


async def test_an_album_moved_out_and_back_keeps_its_paid_tracks(
    tmp_path: Path,
) -> None:
    root = tmp_path / "music"
    root.mkdir()
    provider = _Provider()
    async with running(root, provider.producer) as daemon:
        folder = await _eleven_kept(daemon, provider, root)
        folder.chmod(0o755)
        away = folder.rename(tmp_path / "away")
        assert await daemon.listed() == {}
        daemon.service.changes.emit()  # any change while the folder is away
        away.rename(folder)
        (row,) = (await daemon.listed()).values()
        lost = row["unrecorded"]
        assert isinstance(lost, list)
        assert len(lost) == 11

        await daemon.create("techno")
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unrecorded"]) == (12, [])
        assert (_mp3s(folder), len(provider.paid)) == (_TRACKS, 12)


async def test_only_a_remove_that_succeeds_forgets_the_paid_tracks(
    tmp_path: Path,
) -> None:
    provider = _Provider()
    async with running(tmp_path, provider.producer) as daemon:
        folder = await _eleven_kept(daemon, provider, tmp_path)
        (album,) = daemon.service.catalog_albums()
        creator = daemon.service.creator
        try:
            refused = await daemon.remove(album.id.value)
            kept = len(creator.unrecorded(album.id))
        finally:
            folder.chmod(0o755)
        assert (refused, kept) == ("error", 11)
        assert await daemon.remove(album.id.value) == "removed"
        assert creator.unrecorded(album.id) == ()


@pytest.mark.parametrize("new_name", ["Renamed", "New-{}"])
async def test_the_track_of_music_new_lands_in_the_renamed_folder(
    tmp_path: Path, new_name: str
) -> None:
    provider = _Provider(at_once=0)
    async with running(tmp_path, provider.producer) as daemon:
        asked = asyncio.create_task(daemon.ask("music_new", base_prompt="warm pads"))
        await until(lambda: len(provider.paid) == 1)
        (folder,) = tmp_path.iterdir()
        renamed = folder.rename(tmp_path / new_name.format(folder.name))
        assert await daemon.listed() == {}  # still being made
        provider.answer.set()
        reply = await asked
        assert reply["type"] == "album"
        rows = await daemon.listed()
        assert rows[str(reply["album_id"])]["ready"] == 1
        assert (_mp3s(renamed), len(provider.paid)) == (["001.mp3"], 1)
        assert list(tmp_path.iterdir()) == [renamed]


async def test_a_refused_music_new_leaves_no_renamed_folder(tmp_path: Path) -> None:
    provider = _Provider(at_once=0)
    async with running(tmp_path, provider.producer) as daemon:
        asked = asyncio.create_task(daemon.ask("music_new", base_prompt="warm pads"))
        await until(lambda: len(provider.paid) == 1)
        (folder,) = tmp_path.iterdir()
        folder.rename(tmp_path / "Renamed")
        provider.fault = ProviderTransportError("connection lost")
        provider.answer.set()
        reply = await asked
        assert reply["type"] == "error"
        assert list(tmp_path.iterdir()) == []


async def test_a_track_of_music_new_that_cannot_be_saved_is_left_for_the_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "music"
    root.mkdir()
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    provider = _Provider(at_once=0)
    async with running(root, provider.producer) as daemon:
        asked = asyncio.create_task(daemon.ask("music_new", base_prompt="warm pads"))
        await until(lambda: len(provider.paid) == 1)
        (folder,) = root.iterdir()
        folder.chmod(0o555)
        provider.answer.set()
        try:
            reply = await asked
        finally:
            folder.chmod(0o755)
    del asked
    gc.collect()
    (audio,) = temporary.glob("*/*.mp3")
    assert reply["type"] == "error"
    assert reply["message"] == (
        "the track was made but could not be saved (Permission denied); "
        f"its audio is in {audio}"
    )
    assert audio.read_bytes().endswith(b"audio")


async def _asked_and_waiting(daemon: MusicDaemon, provider: _Provider) -> _Asked:
    """Ask for one ``music new`` track; return once its request is waiting."""
    asked = asyncio.create_task(daemon.ask("music_new", base_prompt="warm pads"))
    await until(lambda: len(provider.paid) == 1)
    return asked


@pytest.fixture
def temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return the test's own folder for temporary files."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return an empty music folder."""
    folder = tmp_path / "music"
    folder.mkdir()
    return folder


async def test_a_stop_leaves_the_audio_of_every_unsaved_track(
    root: Path, temporary: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A captured warning holds its exception, whose frames hold the audio.
    caplog.set_level(logging.ERROR, logger="punt_vox")
    provider = _Provider()
    async with running(root, provider.producer) as daemon:
        folder = await _eleven_kept(daemon, provider, root)
        folder.chmod(0o755)
        (album,) = daemon.service.catalog_albums()
        creator = daemon.service.creator
        creator.shutdown()
        creator.forget(album.id)  # the memory of a stopped daemon is gone
    gc.collect()
    left = list(temporary.glob("*/*.mp3"))
    assert len(left) == 11
    assert all(audio.read_bytes().endswith(b"audio") for audio in left)
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert all(any(str(audio) in line for line in errors) for audio in left)


async def test_a_track_saved_later_leaves_no_temporary_folder(
    root: Path, temporary: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A captured warning holds its exception, whose frames hold the audio.
    caplog.set_level(logging.ERROR, logger="punt_vox")
    provider = _Provider()
    async with running(root, provider.producer) as daemon:
        folder = await _eleven_kept(daemon, provider, root)
        folder.chmod(0o755)
        await daemon.create("techno")
    del daemon, provider
    gc.collect()
    assert _mp3s(folder) == _TRACKS
    assert list(temporary.iterdir()) == []


async def test_music_new_says_why_its_audio_cannot_be_written(
    root: Path, temporary: Path
) -> None:
    provider = _Provider(at_once=0)
    async with running(root, provider.producer) as daemon:
        asked = await _asked_and_waiting(daemon, provider)
        (staged,) = temporary.iterdir()
        staged.chmod(0o555)
        provider.answer.set()
        reply = await asked
    assert reply["type"] == "error"
    assert reply["message"] == "cannot write a track's audio: Permission denied"
    assert list(root.iterdir()) == []


async def test_music_new_leaves_the_audio_it_cannot_tag(
    root: Path, temporary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_self: PartTags, _path: Path) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(PartTags, "write_to", refuse)
    provider = _Provider()
    async with running(root, provider.producer) as daemon:
        reply = await daemon.ask("music_new", base_prompt="warm pads")
    gc.collect()
    (audio,) = temporary.glob("*/*.mp3")
    assert reply["type"] == "error"
    assert reply["message"] == (
        "the track was made but could not be tagged (No space left on device); "
        f"its audio is in {audio}"
    )
    assert audio.read_bytes() == b"audio"
    assert list(root.iterdir()) == []


async def test_music_new_without_any_audio_is_an_error_and_leaves_no_folder(
    root: Path, temporary: Path
) -> None:
    provider = _Provider()
    provider.audio = []
    async with running(root, provider.producer) as daemon:
        reply = await daemon.ask("music_new", base_prompt="warm pads")
    gc.collect()
    assert reply["type"] == "error"
    assert reply["message"] == "provider stream returned no audio data"
    assert (list(root.iterdir()), list(temporary.iterdir())) == ([], [])

"""Tests for music based on a saved album: what the new tracks record of it."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.track_origin import BasedOn
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mp3_file import read_tags, write_tags
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_tags import PartTags

from .conftest import make_creations, make_service, ready_entry, seed_album
from .creation_fakes import ScriptedProducer

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.creation import CreationStart
    from punt_vox.daemon.programs.service import ProgramService

_PROMPTS = PromptSet("warm synthwave", ())


def _service(root: Path) -> ProgramService:
    """Return a service over an album whose track 2 failed and track 3 is titled."""
    locator = seed_album(root, 1, name="Dawn Patrol", album_id="1a2b3c")
    store = FilesystemProgramStore(root).open(locator)
    store.record(PartEntry(2, "002.mp3", PartStatus.FAILED, reason="bad_prompt"))
    store.record(ready_entry(3))
    _title(root / locator / "003.mp3", "First Light")
    return make_service(
        root, make_creations(ScriptedProducer(lambda _track, _call: None))
    )


def _title(audio: Path, title: str) -> None:
    audio.write_bytes(b"audio")
    write_tags(PartTags(title, "Dawn Patrol", "synthwave", 3, 3), audio)


async def _made(service: ProgramService, request: StartRequest) -> CreationStart:
    start = service.creator.create(request)
    async with asyncio.timeout(5):
        while service.creator.making():
            await asyncio.sleep(0)
    return start


def _based_on(ref: str, track: int | None = None) -> StartRequest:
    return StartRequest(
        name="mix",
        prompts=_PROMPTS,
        user_request="slower",
        based_on=ref,
        based_on_track=track,
    )


def _recorded(root: Path) -> BasedOn:
    (audio,) = root.glob("*mix*/001.mp3")
    return read_tags(audio).origin.based_on


@pytest.mark.parametrize("ref", ["1a2b3c", "Dawn Patrol"])
async def test_the_source_is_named_as_it_is_now(tmp_path: Path, ref: str) -> None:
    start = await _made(_service(tmp_path), _based_on(ref, 3))
    source = BasedOn("1a2b3c", "Dawn Patrol", 3, "First Light")
    assert _recorded(tmp_path) == source
    outcome = start.outcome()
    assert (outcome.user_request, outcome.based_on) == ("slower", source)


async def test_an_album_as_a_whole_is_a_source(tmp_path: Path) -> None:
    await _made(_service(tmp_path), _based_on("1a2b3c"))
    assert _recorded(tmp_path) == BasedOn("1a2b3c", "Dawn Patrol")


@pytest.mark.parametrize("title", ["Track 3", "", "003"])
async def test_a_stand_in_is_not_recorded_as_a_title(
    tmp_path: Path, title: str, caplog: pytest.LogCaptureFixture
) -> None:
    service = _service(tmp_path)
    (audio,) = tmp_path.glob("*1a2b3c/003.mp3")
    _title(audio, title)
    await _made(service, _based_on("1a2b3c", 3))
    assert _recorded(tmp_path) == BasedOn("1a2b3c", "Dawn Patrol", 3)
    assert "no title" in caplog.text


async def test_a_source_file_that_is_damaged_has_no_title(tmp_path: Path) -> None:
    service = _service(tmp_path)
    (audio,) = tmp_path.glob("*1a2b3c/003.mp3")
    audio.unlink()
    await _made(service, _based_on("1a2b3c", 3))
    assert _recorded(tmp_path) == BasedOn("1a2b3c", "Dawn Patrol", 3)


@pytest.mark.parametrize(
    ("ref", "track", "reason"),
    [
        ("Dusk", None, "no album named 'Dusk'"),
        ("1a2b3c", 2, "no finished track 2"),
        ("1a2b3c", 0, "no finished track 0"),
        ("1a2b3c", 9, "no finished track 9"),
    ],
)
async def test_a_source_that_does_not_exist_makes_no_album(
    tmp_path: Path, ref: str, track: int | None, reason: str
) -> None:
    service = _service(tmp_path)
    with pytest.raises(ValueError, match=reason):
        service.creator.create(_based_on(ref, track))
    assert len(list(tmp_path.glob("*/manifest.json"))) == 1


async def test_a_call_that_makes_nothing_records_nothing(tmp_path: Path) -> None:
    service = _service(tmp_path)
    await _made(service, _based_on("1a2b3c"))
    again = (await _made(service, _based_on("1a2b3c"))).outcome()
    assert again.started == ()
    assert not {"user_request", "based_on"} & again.to_dict().keys()


async def test_an_unlisted_track_is_known_by_its_prompt_and_keeps_its_record(
    tmp_path: Path,
) -> None:
    """A track whose manifest write was lost is listed again, not made again."""
    service = _service(tmp_path)
    await _made(service, _based_on("1a2b3c", 3))
    (audio,) = tmp_path.glob("*mix*/001.mp3")
    before = audio.read_bytes()
    manifest = audio.with_name("manifest.json")
    record = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**record, "parts": []}))

    fresh = make_service(
        tmp_path, make_creations(ScriptedProducer(lambda _track, _call: None))
    )
    await _made(fresh, _based_on("1a2b3c", 3))

    assert audio.read_bytes() == before
    assert _recorded(tmp_path).title == "First Light"

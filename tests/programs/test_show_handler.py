"""Tests for the ``program_show`` wire handler -- the parts of one program."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from shutil import rmtree
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.program_view import (
    FaultState,
    PartFault,
    PartView,
    ProgramView,
)
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.show_handler import ShowHandler

from .conftest import (
    make_creations,
    make_service,
    ready_entry,
    seed_album,
)
from .creation_fakes import ScriptedProducer, always_transient

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.service import ProgramService


@final
class _WebSocket:
    """Record every payload the handler sends."""

    __slots__ = ("sent",)
    sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sent = []
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)


async def _reply(
    service: ProgramService, root: Path, program: object
) -> dict[str, object]:
    """Ask for *program* and return the one reply."""
    ws = _WebSocket()
    library = MusicLibrary(service.catalog, root)
    handler = ShowHandler(service, library, AlbumListReader())
    await handler({"id": "s1", "program": program}, cast("WebSocket", ws))
    (reply,) = ws.sent
    return reply


async def _view(service: ProgramService, root: Path, program: str) -> ProgramView:
    reply = await _reply(service, root, program)
    assert (reply["type"], reply["id"]) == ("program_show", "s1"), reply
    return ProgramView.from_wire(JsonObject(reply, "program_show"))


def _with_a_gap(root: Path) -> None:
    """Seed an album whose track 2 failed, so its part 2 is track 3."""
    locator = seed_album(root, 1, name="Night Drive", album_id="a3f1c9")
    store = FilesystemProgramStore(root).open(locator)
    store.record(PartEntry(2, "002.mp3", PartStatus.FAILED, reason="bad_prompt"))
    store.record(ready_entry(3))


@pytest.mark.parametrize("program", ["a3f1c9", "Night Drive", " Night Drive "])
async def test_an_id_or_a_name_finds_the_program(tmp_path: Path, program: str) -> None:
    _with_a_gap(tmp_path)
    view = await _view(make_service(tmp_path), tmp_path, program)
    assert (view.summary.id, view.summary.name) == ("a3f1c9", "Night Drive")
    assert (view.summary.ready, view.summary.failed) == (2, 1)


async def test_a_part_has_the_number_play_takes_and_its_track(tmp_path: Path) -> None:
    _with_a_gap(tmp_path)
    view = await _view(make_service(tmp_path), tmp_path, "a3f1c9")
    assert view.parts == (
        PartView(1, 1, "Track 1", 120_000),
        PartView(2, 3, "Track 3", 120_000, unreadable="No such file or directory"),
    )


async def test_a_failed_track_is_a_fault_with_its_reason(tmp_path: Path) -> None:
    _with_a_gap(tmp_path)
    view = await _view(make_service(tmp_path), tmp_path, "a3f1c9")
    assert view.faults == (PartFault(2, FaultState.FAILED, "bad_prompt"),)


async def test_a_track_an_outage_left_unmade_is_a_fault(tmp_path: Path) -> None:
    producer = ScriptedProducer(always_transient(1))
    service = make_service(tmp_path, make_creations(producer))
    prompts = PromptSet("deep techno", ())
    start = service.creator.create(StartRequest(name="mix", prompts=prompts))
    assert start.outcome().album_id is not None
    async with asyncio.timeout(5):
        while service.creator.making():
            await asyncio.sleep(0)

    view = await _view(service, tmp_path, "mix")

    assert view.parts == ()
    assert [(fault.track, fault.state) for fault in view.faults] == [(1, "unmade")]
    assert view.faults[0].reason


async def _created(service: ProgramService, *requests: StartRequest) -> None:
    """Make the tracks of each request in turn."""
    for request in requests:
        service.creator.create(request)
        async with asyncio.timeout(5):
            while service.creator.making():
                await asyncio.sleep(0)


async def test_a_new_track_gives_back_how_it_was_made(tmp_path: Path) -> None:
    service = make_service(
        tmp_path, make_creations(ScriptedProducer(lambda _track, _call: None))
    )
    prompts = PromptSet("warm synthwave", ("slow arpeggio", "half-time drums"))
    await _created(
        service, StartRequest("synthwave", "calm", name="mix", prompts=prompts)
    )

    view = await _view(service, tmp_path, "mix")

    assert [part.prompt for part in view.parts] == [
        "warm synthwave slow arpeggio",
        "warm synthwave half-time drums",
    ]
    (origin,) = {part.origin for part in view.parts}
    assert (origin.base_prompt, origin.style, origin.mood) == (
        "warm synthwave",
        "synthwave",
        "calm",
    )
    made = datetime.strptime(origin.date, "%Y-%m-%dT%H:%M:%S%z")
    assert abs(datetime.now(UTC) - made) < timedelta(minutes=1)


async def test_a_track_vox_made_whose_file_lost_its_tags_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Without its header a file reads as one that never had a tag."""
    service = make_service(
        tmp_path, make_creations(ScriptedProducer(lambda _track, _call: None))
    )
    await _created(service, StartRequest(name="mix", prompts=PromptSet("drone", ())))
    (audio,) = tmp_path.glob("*/001.mp3")
    audio.write_bytes(bytes(10) + audio.read_bytes()[10:])

    (part,) = (await _view(service, tmp_path, "mix")).parts

    assert (part.prompt, part.unreadable) == ("drone", "the file has no tags")
    assert "no tags read from 001.mp3: the file has no tags" in caplog.text


async def test_a_style_and_mood_nobody_asked_for_are_not_in_the_record(
    tmp_path: Path,
) -> None:
    service = make_service(
        tmp_path, make_creations(ScriptedProducer(lambda _track, _call: None))
    )
    await _created(service, StartRequest(name="mix", prompts=PromptSet("drone", ())))
    (part,) = (await _view(service, tmp_path, "mix")).parts
    assert (part.origin.style, part.origin.mood) == ("", "")


async def test_two_creations_in_one_album_are_two_records(tmp_path: Path) -> None:
    service = make_service(
        tmp_path, make_creations(ScriptedProducer(lambda _track, _call: None))
    )
    await _created(
        service,
        StartRequest("jazz", name="mix", prompts=PromptSet("slow jazz", ("a", "b"))),
        StartRequest("funk", program="mix", prompts=PromptSet("fast funk", ())),
    )
    reply = await _reply(service, tmp_path, "mix")
    origins = [
        JsonObject.coerce(item, "origin")
        for item in JsonObject(reply, "show").require_list("origins")
    ]
    assert [(o.require_list("parts"), o.require_str("style")) for o in origins] == [
        ((1, 2), "jazz"),
        ((3,), "funk"),
    ]


async def test_a_program_that_cannot_be_read_says_why(tmp_path: Path) -> None:
    locator = seed_album(tmp_path, 1)
    service = make_service(tmp_path)
    (tmp_path / locator / "manifest.json").write_text("{torn")
    view = await _view(service, tmp_path, "a3f1c9")
    assert view.summary.error is not None
    assert (view.parts, view.faults) == ((), ())


@pytest.mark.parametrize("program", ["nothing", "bbbbbb", "../../etc", "", "  ", None])
async def test_an_unknown_program_is_refused(tmp_path: Path, program: object) -> None:
    seed_album(tmp_path, 1)
    reply = await _reply(make_service(tmp_path), tmp_path, program)
    assert reply["type"] == "error"


async def test_a_program_removed_while_it_is_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row reader leaves out an album that is gone; the reply names it."""
    locator = seed_album(tmp_path, 1)
    service = make_service(tmp_path)
    loop = asyncio.get_running_loop()
    has_read = asyncio.Event()
    is_removed = threading.Event()
    original_read = Album.read

    def read(album: Album) -> AlbumManifest:
        manifest = original_read(album)
        loop.call_soon_threadsafe(has_read.set)
        assert is_removed.wait(timeout=5), "the program was never removed"
        return manifest

    monkeypatch.setattr(Album, "read", read)
    waiting = asyncio.create_task(_reply(service, tmp_path, "a3f1c9"))
    try:
        await asyncio.wait_for(has_read.wait(), timeout=5)
        rmtree(tmp_path / locator)
        service.catalog.remove(AlbumId("a3f1c9"))
    finally:
        is_removed.set()
    reply = await waiting
    assert reply["type"] == "error"
    assert "a3f1c9" in str(reply["message"])

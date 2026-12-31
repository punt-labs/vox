"""Tests for the program wire handlers -- thin adapters over the service.

Each handler is driven with a fake WebSocket (records ``send_json``) and a real
filesystem-backed :class:`ProgramService`; posted commands are applied via
``run_once`` so the reply shape *and* the resulting daemon state are asserted.
The handlers never mutate the source -- they POST a signal the sole writer
applies -- so a rejected or unresolvable command surfaces as a boundary error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import threading
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.daemon.programs import creation_notes
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler
from punt_vox.daemon.programs.filesystem_store import FilesystemPartStore
from punt_vox.daemon.programs.list_handler import ListHandler
from punt_vox.daemon.programs.on_handler import OnHandler
from punt_vox.daemon.programs.producer_errors import ProducerBadInputError
from punt_vox.daemon.programs.select_handler import SelectHandler
from punt_vox.daemon.programs.status_handler import StatusHandler
from punt_vox.daemon.programs.stop_handler import StopHandler
from punt_vox.daemon.programs.transport_handler import TransportHandler

from .conftest import QuietProducer, make_creations, make_service, seed_album
from .creation_fakes import GatedProducer, ScriptedProducer, always_transient

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.service import ProgramService
    from punt_vox.daemon.types import MessageHandler


@final
class FakeWebSocket:
    """Record every ``send_json`` payload the handler emits."""

    __slots__ = ("sent",)
    sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sent = []
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)


_PROMPTS: dict[str, object] = {
    "base_prompt": "warm pads",
    "variations": [f"variation {i}" for i in range(1, 13)],
}


def _refuse_some(track: int, _call: int) -> Exception | None:
    """Refuse tracks 4 and 9, each with a reason naming it; make the rest."""
    return ProducerBadInputError(f"track {track} refused") if track in {4, 9} else None


def _service(tmp_path: Path) -> ProgramService:
    return make_service(tmp_path / "programs")


async def _reply(handler: MessageHandler, msg: dict[str, object]) -> dict[str, object]:
    """Invoke ``handler`` with ``msg`` and return the single reply it sent."""
    ws = FakeWebSocket()
    await handler(msg, cast("WebSocket", ws))
    return ws.sent[0]


class TestStatusHandler:
    async def test_status_reports_failed_tracks(self, tmp_path: Path) -> None:
        refuse = ScriptedProducer(lambda _t, _c: ProducerBadInputError("bad_prompt"))
        creations = make_creations(refuse)
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(StatusHandler(service, AlbumListReader()), {"id": "s"})
        status = reply["status"]
        assert isinstance(status, dict)
        assert status["creation"] == ["mix: 12 track(s) failed (last: bad_prompt)"]

    async def test_status_reports_a_creation_under_way(self, tmp_path: Path) -> None:
        creations = make_creations(GatedProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        reply = await _reply(StatusHandler(service, AlbumListReader()), {"id": "s"})
        creations.shutdown()
        await creations.join()
        status = reply["status"]
        assert isinstance(status, dict)
        assert status["creation"] == ["making: mix"]

    async def test_status_reports_tracks_an_outage_left_unmade(
        self, tmp_path: Path
    ) -> None:
        creations = make_creations(ScriptedProducer(always_transient(4)))
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(StatusHandler(service, AlbumListReader()), {"id": "s"})
        status = reply["status"]
        assert isinstance(status, dict)
        note = (
            "mix: 1 track(s) not made (429 Too Many Requests);"
            " run music create to retry"
        )
        assert status["creation"] == [note]

    async def test_a_creation_note_failure_degrades_to_no_notes(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def boom(_self: AlbumListReader, _service: ProgramService) -> object:
            raise RuntimeError("scan blew up")

        monkeypatch.setattr(AlbumListReader, "read", boom)
        with caplog.at_level(logging.WARNING):
            reply = await _reply(
                StatusHandler(_service(tmp_path), AlbumListReader()), {"id": "1"}
            )
        status = reply["status"]
        assert isinstance(status, dict)
        assert (status["creation"], status["mode"], "scan blew up" in caplog.text) == (
            [],
            "off",
            True,
        )

    async def test_status_does_not_wait_on_a_slow_catalog_scan(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def slow(_self: AlbumListReader, _service: ProgramService) -> object:
            await asyncio.sleep(60)
            return []

        monkeypatch.setattr(AlbumListReader, "read", slow)
        monkeypatch.setattr(creation_notes, "NOTES_WAIT_SECONDS", 0.05)
        with caplog.at_level(logging.WARNING):
            reply = await asyncio.wait_for(
                _reply(
                    StatusHandler(_service(tmp_path), AlbumListReader()), {"id": "1"}
                ),
                timeout=5,
            )
        status = reply["status"]
        assert isinstance(status, dict)
        assert (status["creation"], "still reading the catalog" in caplog.text) == (
            [],
            True,
        )

    async def test_idle_status_reports_no_creation(self, tmp_path: Path) -> None:
        reply = await _reply(
            StatusHandler(_service(tmp_path), AlbumListReader()), {"id": "1"}
        )
        status = reply["status"]
        assert isinstance(status, dict)
        assert status["creation"] == []

    async def test_idle_status(self, tmp_path: Path) -> None:
        reply = await _reply(
            StatusHandler(_service(tmp_path), AlbumListReader()), {"id": "1"}
        )
        assert reply["type"] == "program_status"
        assert reply["id"] == "1"
        assert isinstance(reply["status"], dict)
        assert reply["status"]["mode"] == "off"

    async def test_status_reflects_a_replayed_selection(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        await _reply(SelectHandler(service), {"id": "p", "style": "trance"})
        await service.run_once()
        reply = await _reply(StatusHandler(service, AlbumListReader()), {"id": "s"})
        status = reply["status"]
        assert isinstance(status, dict)
        assert status["now_playing"] is not None


class TestMutatingHandlers:
    async def test_on_acks_and_starts_a_creation(self, tmp_path: Path) -> None:
        creations = make_creations(QuietProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        reply = await _reply(OnHandler(service), msg)
        creating = service.creator.making()
        await creations.join()
        assert reply["started"] == list(range(1, 13))
        assert len(creating) == 1

    async def test_on_with_nothing_to_make_says_so(self, tmp_path: Path) -> None:
        creations = make_creations(QuietProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(OnHandler(service), {**msg, "id": "2"})
        assert (reply["applied"], reply["started"]) == (False, [])
        assert str(reply["message"]).startswith("no tracks to make")

    async def test_on_names_failed_tracks_as_the_reason(self, tmp_path: Path) -> None:
        refuse = ScriptedProducer(lambda _t, _c: ProducerBadInputError("bad_prompt"))
        creations = make_creations(refuse)
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(OnHandler(service), {**msg, "id": "2"})
        assert "12 failed" in str(reply["message"])

    async def test_on_while_a_creation_runs_says_so(self, tmp_path: Path) -> None:
        creations = make_creations(GatedProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        reply = await _reply(OnHandler(service), {**msg, "id": "2"})
        creations.shutdown()
        await creations.join()
        assert "already being made" in str(reply["message"])

    async def test_on_starts_no_playback(self, tmp_path: Path) -> None:
        creations = make_creations(QuietProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        assert service.status().is_idle

    async def test_on_without_prompts_is_refused(self, tmp_path: Path) -> None:
        service = _service(tmp_path)
        reply = await _reply(OnHandler(service), {"id": "1", "style": "t"})
        assert (reply["type"], service.catalog_albums()) == ("error", ())

    async def test_off_acks(self, tmp_path: Path) -> None:
        reply = await _reply(StopHandler(_service(tmp_path)), {"id": "9"})
        assert reply == {"type": "program_stop", "id": "9"}

    async def test_next_acks(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        await _reply(SelectHandler(service), {"id": "p", "style": "trance"})
        await service.run_once()
        handlers = TransportHandler.handlers(service)
        reply = await _reply(handlers["program_next"], {"id": "2"})
        assert reply == {"type": "program_next", "id": "2"}
        await service.run_once()
        reply = await _reply(handlers["program_prev"], {"id": "3"})
        assert reply == {"type": "program_prev", "id": "3"}

    @pytest.mark.parametrize("queued_stop", [False, True])
    async def test_next_and_prev_follow_a_queued_replay(
        self, tmp_path: Path, queued_stop: bool
    ) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        if queued_stop:
            await _reply(StopHandler(service), {"id": "s"})
        await _reply(SelectHandler(service), {"id": "p", "style": "trance"})
        assert service.status().is_idle
        handlers = TransportHandler.handlers(service)
        assert await _reply(handlers["program_next"], {"id": "n"}) == {
            "type": "program_next",
            "id": "n",
        }
        assert await _reply(handlers["program_prev"], {"id": "b"}) == {
            "type": "program_prev",
            "id": "b",
        }
        async with asyncio.timeout(1):
            if queued_stop:
                await service.run_once()
            await service.run_once()
            await service.run_once()
            advanced = service.status().now_playing
            assert advanced is not None and advanced.index == 2
            await service.run_once()
        stepped_back = service.status().now_playing
        assert stepped_back is not None and stepped_back.index == 1
        await _reply(StopHandler(service), {"id": "s"})
        await service.run_once()
        assert (await _reply(handlers["program_next"], {"id": "n"}))["applied"] is False

    @pytest.mark.parametrize("wire_type", ["program_next", "program_prev"])
    @pytest.mark.parametrize("initially_active", [False, True])
    async def test_step_after_queued_start_then_stop(
        self, tmp_path: Path, wire_type: str, initially_active: bool
    ) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        if initially_active:
            await _reply(SelectHandler(service), {"id": "a", "style": "trance"})
            await service.run_once()
        await _reply(SelectHandler(service), {"id": "p", "style": "trance"})
        await _reply(StopHandler(service), {"id": "s"})
        assert service.status().is_idle is not initially_active

        reply = await _reply(TransportHandler.handlers(service)[wire_type], {"id": "t"})

        assert reply == {
            "type": wire_type,
            "id": "t",
            "applied": False,
            "message": "Nothing playing.",
        }
        await service.run_once()
        await service.run_once()
        assert service.status().is_idle

    @pytest.mark.parametrize("wire_type", ["program_next", "program_prev"])
    async def test_next_and_prev_report_nothing_playing(
        self,
        tmp_path: Path,
        wire_type: str,
    ) -> None:
        service = _service(tmp_path)
        reply = await _reply(TransportHandler.handlers(service)[wire_type], {"id": "2"})
        assert reply == {
            "type": wire_type,
            "applied": False,
            "message": "Nothing playing.",
            "id": "2",
        }
        assert service.status().is_idle

    @pytest.mark.parametrize("wire_type", ["program_pause", "program_resume"])
    @pytest.mark.parametrize("stopped_program", [False, True])
    async def test_pause_and_resume_report_nothing_playing(
        self,
        tmp_path: Path,
        wire_type: str,
        stopped_program: bool,
    ) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        if stopped_program:
            service.replay_album(AlbumId("a3f1c9"))
            await service.run_once()
            service.stop()
            await service.run_once()
        reply = await _reply(TransportHandler.handlers(service)[wire_type], {"id": "2"})
        assert reply == {
            "type": wire_type,
            "applied": False,
            "message": "Nothing playing.",
            "id": "2",
        }
        assert service.status().mode.value == "off"

    async def test_select_by_tags_acks_and_plays(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, 3, style="trance", vibe="calm")
        service = _service(tmp_path)
        reply = await _reply(
            SelectHandler(service), {"id": "3", "style": "trance", "vibe": "calm"}
        )
        assert reply == {"type": "program_select", "id": "3"}
        await service.run_once()
        assert service.status().now_playing is not None

    async def test_select_normalizes_tags_to_match_the_mint_form(
        self, tmp_path: Path
    ) -> None:
        # The on-path stores canonical (trimmed) tags; the select path must apply
        # the same normalization, so a whitespace-padded query still matches.
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        reply = await _reply(
            SelectHandler(service), {"id": "3", "style": "  trance  ", "vibe": " calm "}
        )
        # Matched despite the whitespace, rather than a "no albums match" error.
        assert reply == {"type": "program_select", "id": "3"}
        await service.run_once()
        assert service.status().now_playing is not None

    async def test_select_no_match_is_an_error(self, tmp_path: Path) -> None:
        reply = await _reply(
            SelectHandler(_service(tmp_path)), {"id": "3", "style": "ghost"}
        )
        assert reply["type"] == "error"
        assert "no albums match" in str(reply["message"])

    async def test_select_ignores_unknown_field_and_replays_last_played(
        self, tmp_path: Path
    ) -> None:
        # An unknown field ("id_arg") is neither the album_id nor a tag axis, so it
        # is ignored: with no album_id and no tags this is the bare-``play`` path,
        # which repeats the last-played album -- and with none played yet, errors.
        reply = await _reply(
            SelectHandler(_service(tmp_path)), {"id": "3", "id_arg": "x"}
        )
        assert reply["type"] == "error"
        assert "no album played yet" in str(reply["message"])

    @pytest.mark.parametrize("field", ["album_id", "style", "name"])
    async def test_select_non_string_field_is_an_error(
        self, tmp_path: Path, field: str
    ) -> None:
        # A present-but-wrong-typed field is a malformed request, not an absent
        # one: it must reply with an error rather than silently ignoring the field
        # and falling through to a catch-all tag query.
        reply = await _reply(SelectHandler(_service(tmp_path)), {"id": "3", field: 123})
        assert reply["type"] == "error"
        assert field in str(reply["message"])
        assert "must be a string" in str(reply["message"])


class TestListHandler:
    async def test_reads_album_manifests_outside_event_loop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seed_album(tmp_path / "programs", 1)
        service = _service(tmp_path)
        loop_thread = threading.get_ident()
        read_threads: list[int] = []
        original_read = Album.read

        def read(album: Album) -> AlbumManifest:
            read_threads.append(threading.get_ident())
            return original_read(album)

        monkeypatch.setattr(Album, "read", read)
        reply = await _reply(ListHandler(service, AlbumListReader()), {"id": "5"})

        assert reply["type"] == "program_list"
        assert len(read_threads) == 1
        assert read_threads[0] != loop_thread, "album manifest read on the daemon loop"

    async def test_lists_albums_with_tags_and_counts(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        seed_album(root, 1, style="lofi", vibe="focus", album_id="7b2e04")
        reply = await _reply(
            ListHandler(_service(tmp_path), AlbumListReader()), {"id": "5"}
        )
        assert reply["type"] == "program_list"
        programs = reply["programs"]
        assert isinstance(programs, list)
        assert {p["id"] for p in programs} == {"a3f1c9", "7b2e04"}
        trance = next(p for p in programs if p["id"] == "a3f1c9")
        assert trance["style"] == "trance"
        assert trance["vibe"] == "calm"
        assert trance["ready"] == 2

    async def test_lists_failed_tracks_and_the_last_reason(
        self, tmp_path: Path
    ) -> None:
        creations = make_creations(ScriptedProducer(_refuse_some))
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(ListHandler(service, AlbumListReader()), {"id": "5"})
        programs = reply["programs"]
        assert isinstance(programs, list)
        (album,) = programs
        assert (album["ready"], album["failed"], album["last_failure"]) == (
            10,
            2,
            "track 9 refused",
        )

    async def test_lists_a_track_that_could_not_be_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = FilesystemPartStore.record

        def disk_full_for_track_4(self: FilesystemPartStore, entry: PartEntry) -> None:
            if entry.index == 4:
                raise OSError(28, "No space left on device")
            real(self, entry)

        monkeypatch.setattr(FilesystemPartStore, "record", disk_full_for_track_4)
        creations = make_creations(QuietProducer())
        service = make_service(tmp_path / "programs", creations)
        msg = {"id": "1", "style": "t", "vibe": "calm", "name": "mix", **_PROMPTS}
        await _reply(OnHandler(service), msg)
        await creations.join()
        reply = await _reply(ListHandler(service, AlbumListReader()), {"id": "5"})
        programs = reply["programs"]
        assert isinstance(programs, list)
        (album,) = programs
        assert album["unrecorded"] == [
            "track 4 was made but not recorded: [Errno 28] No space left on device"
        ]

    async def test_empty_catalogue(self, tmp_path: Path) -> None:
        reply = await _reply(
            ListHandler(_service(tmp_path), AlbumListReader()), {"id": "6"}
        )
        assert reply["programs"] == []

    @pytest.mark.parametrize("read_before_remove", [False, True])
    async def test_omits_album_removed_during_read_without_logging_a_fault(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        read_before_remove: bool,
    ) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1)
        service = _service(tmp_path)
        loop = asyncio.get_running_loop()
        read_started = asyncio.Event()
        resume_read = threading.Event()
        original_read = Album.read

        def read(album: Album) -> AlbumManifest:
            manifest = original_read(album) if read_before_remove else None
            loop.call_soon_threadsafe(read_started.set)
            assert resume_read.wait(timeout=5), "catalog removal did not run"
            return original_read(album) if manifest is None else manifest

        monkeypatch.setattr(Album, "read", read)
        async with asyncio.TaskGroup() as tasks:
            listing = tasks.create_task(
                _reply(ListHandler(service, AlbumListReader()), {"id": "7"})
            )
            try:
                await asyncio.wait_for(read_started.wait(), timeout=5)
                shutil.rmtree(root / locator)
                service.catalog.remove(AlbumId("a3f1c9"))
            finally:
                resume_read.set()

        assert listing.result()["programs"] == []
        assert not any(record.levelno >= logging.ERROR for record in caplog.records)

    @pytest.mark.parametrize("missing", [False, True])
    async def test_lists_survive_an_album_gone_unreadable(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, missing: bool
    ) -> None:
        # A list row reads Parts live from disk, so an album deleted after startup
        # raises when its row is built. The query isolates per album -- the broken
        # one is listed with its error (ERROR-logged) and the healthy album is
        # still returned, rather than the whole list tearing the socket down.
        root = tmp_path / "programs"
        seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        gone = seed_album(root, 1, style="lofi", vibe="focus", album_id="7b2e04")
        service = _service(tmp_path)  # scans both into the catalog
        if missing:
            shutil.rmtree(root / gone)
        else:
            manifest_path = root / gone / "manifest.json"
            data = json.loads(manifest_path.read_text())
            data["parts"][0]["index"] = 0
            manifest_path.write_text(json.dumps(data))
        with caplog.at_level(logging.ERROR):
            reply = await _reply(ListHandler(service, AlbumListReader()), {"id": "5"})
        programs = reply["programs"]
        assert isinstance(programs, list)
        errors = {p["id"]: p["error"] for p in programs}
        assert (errors["a3f1c9"], errors["7b2e04"] is not None) == (None, True)
        error_type = "AlbumNotFoundError" if missing else "ValueError"
        assert any(
            "unreadable album 7b2e04" in (message := record.getMessage())
            and error_type in message
            for record in caplog.records
        )


@final
class _RaisingHandler(ProgramCommandHandler):
    """A handler whose ``_run`` raises a chosen exception -- exercises the boundary."""

    __slots__ = ("_error",)
    _error: Exception
    _wire_type = "program_probe"

    def __new__(cls, error: Exception) -> Self:
        self = super().__new__(cls, cast("ProgramService", None))
        self._error = error
        return self

    def _run(self, msg: dict[str, object], /) -> None:
        raise self._error


class TestMutatingBoundary:
    """Every expected domain failure becomes a wire error, not a torn socket.

    ``store.open`` on a deleted album dir raises ``LookupError``; ``store.create``'s
    ``mkdir(exist_ok=False)`` mint-race guard raises ``FileExistsError`` and a full
    or read-only disk raises ``OSError``. Before the fix the boundary caught only
    ``ValueError``, so these escaped, the router tore the socket down, and the
    client saw a generic "connection closed" instead of the cause.
    """

    @pytest.mark.parametrize(
        ("error", "expected_message"),
        [
            # A ValueError is a client rejection: its message echoes the client's
            # own input and crosses verbatim. A LookupError/OSError is a server
            # fault: the wire carries only the generic verdict, never the cause.
            (ValueError("bad request"), "bad request"),
            (LookupError("no saved album at directory 'x'"), "operation failed"),
            (FileExistsError("File exists: 'x'"), "operation failed"),
            (OSError("No space left on device"), "operation failed"),
        ],
    )
    async def test_expected_failures_reply_with_an_error(
        self, error: Exception, expected_message: str
    ) -> None:
        reply = await _reply(_RaisingHandler(error), {"id": "7"})
        assert reply["type"] == "error"
        assert reply["id"] == "7"
        assert reply["message"] == expected_message

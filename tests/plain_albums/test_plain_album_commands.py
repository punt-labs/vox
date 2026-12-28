"""The daemon's own commands on a folder of MP3s, copied in while it runs."""

from __future__ import annotations

import hashlib
import threading
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.plain_album import PlainAlbum
from punt_vox.daemon.programs.plain_folders import PlainFolders
from punt_vox.daemon.programs.wiring import ProgramSubsystem

from .conftest import write_mp3

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.producer import Producer

_FOLDER = "Été 2020"
_ID = PlainAlbum.id_of(_FOLDER).value


@pytest.fixture
def subsystem(root: Path, monkeypatch: pytest.MonkeyPatch) -> ProgramSubsystem:
    """Return a running daemon's music over ``root``, empty when it started."""
    monkeypatch.setattr("punt_vox.daemon.programs.plain_folders._QUIET_SECONDS", 0.0)
    producer = cast("Producer", MagicMock())
    engine = MpvEngine.production(root.parent / "mpv.sock")
    return ProgramSubsystem(root, producer, engine, DaemonSettings)


async def _ask(
    subsystem: ProgramSubsystem, command: str, **fields: object
) -> dict[str, object]:
    socket = MagicMock()
    socket.send_json = AsyncMock()
    await subsystem.handlers()[command]({"id": "1", **fields}, socket)
    return cast("dict[str, object]", socket.send_json.await_args.args[0])


def _copy_in(root: Path) -> dict[str, str]:
    """Put an album in the root and return the checksum of each file."""
    folder = root / _FOLDER
    write_mp3(folder / "02 zwei.mp3", album="Summer", track="2")
    write_mp3(folder / "01 eins.mp3", album="Summer", track="1")
    (folder / "cover.jpg").write_bytes(b"jpeg")
    return _checksums(root)


def _checksums(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


async def test_list_shows_it_at_once(root: Path, subsystem: ProgramSubsystem) -> None:
    _copy_in(root)
    reply = await _ask(subsystem, "program_list")
    (row,) = cast("list[dict[str, object]]", reply["programs"])
    assert (row["id"], row["name"], row["ready"]) == (_ID, "Summer", 2)


async def test_play_by_id_or_name_finds_it(
    root: Path, subsystem: ProgramSubsystem
) -> None:
    _copy_in(root)
    for ref in (_ID, "Summer"):
        reply = await _ask(subsystem, "program_select", album_id=ref)
        assert reply["type"] == "program_select", reply


async def test_get_names_every_track(root: Path, subsystem: ProgramSubsystem) -> None:
    _copy_in(root)
    reply = await _ask(subsystem, "music_manifest", album=_ID)
    parts = cast("list[dict[str, object]]", reply["parts"])
    assert [part["part"] for part in parts] == ["01 eins.mp3", "02 zwei.mp3"]


async def test_refused_commands_say_why_and_change_nothing(
    root: Path, subsystem: ProgramSubsystem
) -> None:
    before = _copy_in(root)
    variations = [f"variation {n}" for n in range(12)]
    refusals = [
        await _ask(subsystem, "music_remove", album=_ID),
        await _ask(
            subsystem,
            "program_on",
            name="Summer",
            base_prompt="jazz",
            variations=variations,
        ),
    ]
    assert [reply["type"] for reply in refusals] == ["error", "error"]
    assert all("vox did not make" in str(reply["message"]) for reply in refusals)
    assert _checksums(root) == before


async def test_tags_are_read_off_the_event_loop(
    root: Path, subsystem: ProgramSubsystem, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_in(root)
    threads: list[threading.Thread] = []
    look = PlainFolders.look

    def tracked(folders: PlainFolders) -> None:
        threads.append(threading.current_thread())
        look(folders)

    monkeypatch.setattr(PlainFolders, "look", tracked)
    await _ask(subsystem, "program_list")
    assert threads
    assert threading.main_thread() not in threads


def test_the_daemon_starts_without_waiting_for_the_tags(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_in(root)
    may_read, looked = threading.Event(), threading.Event()
    look = PlainFolders.look

    def slow(folders: PlainFolders) -> None:
        may_read.wait(20)
        look(folders)
        looked.set()

    monkeypatch.setattr(PlainFolders, "look", slow)
    monkeypatch.setattr("punt_vox.daemon.programs.plain_folders._QUIET_SECONDS", 0.0)
    engine = MpvEngine.production(root.parent / "mpv.sock")
    started = ProgramSubsystem(
        root, cast("Producer", MagicMock()), engine, DaemonSettings
    )
    assert started.service.catalog_albums() == ()
    may_read.set()
    assert looked.wait(20)
    assert len(started.service.catalog_albums()) == 1

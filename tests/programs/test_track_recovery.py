"""Tests for recording the tracks an album made but never wrote down."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
from punt_vox.daemon.programs.creation.track_recovery import TrackRecovery
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.wire_text import SafeText

from .conftest import FakeSleeper
from .creation_fakes import ScriptedProducer, album_request, faulty_record_request

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.creation import AlbumRequest


async def _made_but_unrecorded(tmp_path: Path) -> AlbumRequest:
    """Return a reopened album whose track 3 was made but never recorded."""
    settings = DaemonSettings(parts_at_once=3)
    first = Creations(
        ScriptedProducer(lambda _track, _call: None),
        FakeSleeper(),
        lambda: settings.parts_at_once,
        SafeText.scrub,
    )
    request = faulty_record_request(tmp_path, 3)
    first.start(AlbumId("a3f1c9"), request)
    await first.join()
    (manifest,) = tmp_path.glob("*/manifest.json")
    reopened = FilesystemProgramStore(tmp_path).open(manifest.parent.name)
    return replace(album_request(tmp_path / "scratch"), store=reopened)


def test_nothing_to_recover_reports_nothing_recorded(tmp_path: Path) -> None:
    calls: list[None] = []
    ledger, recovery = AlbumLedger(), TrackRecovery(SafeText.scrub)
    request = album_request(tmp_path).lacking(ledger, adds=False)
    recovery.repair(ledger, request.store, lambda: calls.append(None))
    recovery.recover(ledger, request, lambda: calls.append(None))
    assert calls == []


async def test_a_made_track_is_recorded_without_being_made_again(
    tmp_path: Path,
) -> None:
    request = await _made_but_unrecorded(tmp_path)
    calls: list[None] = []
    ledger = AlbumLedger()
    TrackRecovery(SafeText.scrub).recover(
        ledger, request.lacking(ledger, adds=False), lambda: calls.append(None)
    )
    assert (len(calls), 3 in [p.index for p in request.store.ready_parts()]) == (
        1,
        True,
    )

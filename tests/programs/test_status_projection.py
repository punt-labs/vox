"""Tests for projecting the playing source into a client-facing status."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.programs.active_context import ActiveSelection
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_health import PlaybackHealth
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.status_projection import StatusProjection
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

from .conftest import (
    AvoidRepeatPolicy,
    FakeSleeper,
    FlakyProgramStore,
    GrowingShelf,
    make_manifest,
)

if TYPE_CHECKING:
    from pathlib import Path


def _status(tmp_path: Path, shelf: GrowingShelf, *, empty: bool) -> ProgramStatus:
    selection = Selection((shelf,))
    source = SelectionPlayback(selection, AvoidRepeatPolicy())
    if empty:
        shelf.parts.clear()
        source.rotate()
    projection = StatusProjection(
        ControlChannel(source),
        MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper()),
        PlaybackHealth(),
    )
    return projection.of(ActiveSelection(tmp_path, selection, "radio"))


class TestEmptiedSelection:
    def test_reports_that_playback_stopped_and_why(self, tmp_path: Path) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        summary = _status(tmp_path, shelf, empty=True).summary()
        assert summary.endswith("stopped: no finished tracks are left to play")

    def test_carries_the_reason_as_a_playback_fault(self, tmp_path: Path) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        fault = _status(tmp_path, shelf, empty=True).playback_error
        assert fault is not None
        assert fault.kind is PlaybackFaultKind.NOTHING_TO_PLAY


def _unreadable_album_status(tmp_path: Path) -> tuple[SelectionPlayback, ProgramStatus]:
    """Play an album, make its manifest unreadable, rotate, and read status."""
    store = FlakyProgramStore(make_manifest(1, 2))
    selection = Selection.live(store.scan())
    source = SelectionPlayback(selection, AvoidRepeatPolicy())
    store.failure = OSError(5, "Input/output error")
    source.rotate()
    projection = StatusProjection(
        ControlChannel(source),
        MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper()),
        PlaybackHealth(),
    )
    return source, projection.of(ActiveSelection(tmp_path, selection, "radio"))


class TestUnreadableSelection:
    """A read fault is not an album that is gone: playback carries on."""

    def test_playback_keeps_a_part_to_play(self, tmp_path: Path) -> None:
        source, _ = _unreadable_album_status(tmp_path)
        assert source.playing is not None

    def test_status_names_the_read_fault(self, tmp_path: Path) -> None:
        _, status = _unreadable_album_status(tmp_path)
        fault = status.playback_error
        assert fault is not None
        assert (fault.kind, fault.reason) == (
            PlaybackFaultKind.ALBUM_UNREADABLE,
            "could not read album a3f1c9: [Errno 5] Input/output error",
        )


class TestStoppedSelection:
    """A stopped selection reports why it stopped, not an older read fault."""

    def test_an_album_gone_after_a_read_fault_reports_nothing_to_play(
        self, tmp_path: Path
    ) -> None:
        store = FlakyProgramStore(make_manifest(1, 2))
        selection = Selection.live(store.scan())
        source = SelectionPlayback(selection, AvoidRepeatPolicy())
        store.failure = OSError(5, "Input/output error")
        source.rotate()  # still playing the parts last read
        store.failure = AlbumNotFoundError("no saved album")
        source.rotate()  # the album is gone: playback stops
        projection = StatusProjection(
            ControlChannel(source),
            MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper()),
            PlaybackHealth(),
        )
        fault = projection.of(
            ActiveSelection(tmp_path, selection, "radio")
        ).playback_error
        assert fault is not None
        assert fault.kind is PlaybackFaultKind.NOTHING_TO_PLAY

    def test_a_stopped_selection_reports_no_read_fault(self) -> None:
        store = FlakyProgramStore(make_manifest(1))
        source = SelectionPlayback(Selection.live(store.scan()), AvoidRepeatPolicy())
        store.failure = AlbumNotFoundError("no saved album")
        source.rotate()
        store.failure = OSError(5, "Input/output error")
        assert source.read_fault is None


class TestIdleSource:
    def test_the_idle_source_projects_idle(self, tmp_path: Path) -> None:
        projection = StatusProjection(
            ControlChannel(IdlePlayback()),
            MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper()),
            PlaybackHealth(),
        )
        selection = Selection.from_albums([("album-a", (Part("001.mp3", 1),))])
        status = projection.of(ActiveSelection(tmp_path, selection, "radio"))
        assert status == ProgramStatus.idle()


class TestPlayingSelection:
    def test_reports_the_position(self, tmp_path: Path) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1), Part("002.mp3", 2)])
        summary = _status(tmp_path, shelf, empty=False).summary()
        assert summary.endswith("playing 1 of 2")

    def test_has_no_fault(self, tmp_path: Path) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        assert _status(tmp_path, shelf, empty=False).playback_error is None


class TestStaleTrackError:
    """A last per-track error describes a track that no longer plays."""

    def test_an_emptied_selection_reports_nothing_to_play(self, tmp_path: Path) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        selection = Selection((shelf,))
        source = SelectionPlayback(selection, AvoidRepeatPolicy())
        health = PlaybackHealth()
        health.record(
            Part("001.mp3", 1), "decode failed", PlaybackFaultKind.TRACK_ERROR
        )
        shelf.parts.clear()
        source.rotate()
        projection = StatusProjection(
            ControlChannel(source),
            MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper()),
            health,
        )
        fault = projection.of(
            ActiveSelection(tmp_path, selection, "radio")
        ).playback_error
        assert fault is not None
        assert fault.kind is PlaybackFaultKind.NOTHING_TO_PLAY

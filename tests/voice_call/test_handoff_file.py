"""Tests for :mod:`punt_vox.daemon.voice_call.handoff_file`: the durable copy."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.voice_call.brief import CallBrief
from punt_vox.daemon.voice_call.handoff import Handoff
from punt_vox.daemon.voice_call.handoff_file import HandoffFile
from punt_vox.daemon.voice_call.handoff_note import NoteFields, NoteKind

if TYPE_CHECKING:
    from pathlib import Path

_ID = "d" * 32
_DAY = 86_400.0


def _collecting(tmp_path: Path) -> None:
    brief = CallBrief.from_wire(
        {
            "topic": "t",
            "questions": [
                {"id": "db", "ask": "Which?"},
                {"id": "retry", "ask": "How many?"},
            ],
        }
    )
    handoff = Handoff(brief, _ID, HandoffFile(tmp_path, _ID))
    handoff.go_live()
    handoff.record(NoteFields(NoteKind.ANSWER, "Postgres", "db", None, None))


def test_a_collecting_file_with_no_running_call_reads_as_partial_voxd_stopped(
    tmp_path: Path,
) -> None:
    _collecting(tmp_path)
    wire = HandoffFile.read(tmp_path, _ID)
    assert wire["status"] == "partial"
    assert wire["partial_reason"] == (
        "voxd stopped before the call ended; notes after the last write may be missing"
    )
    assert wire["snapshot"] is True
    assert "stored" not in wire  # Unknown: no write is known to have failed.
    assert wire["unresolved"] == [
        {"question": "retry", "ask": "How many?", "why": "not recorded"}
    ]
    assert "asked" not in wire


def test_a_sealed_file_reads_as_it_was_sealed(tmp_path: Path) -> None:
    path = tmp_path / f"call-{_ID}.handoff.json"
    path.write_text(json.dumps({"call_id": _ID, "status": "complete", "answers": []}))
    assert HandoffFile.read(tmp_path, _ID)["status"] == "complete"


def test_reading_a_call_with_no_file_refuses_naming_the_call(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=f"no handoff was recorded for call {_ID}"):
        HandoffFile.read(tmp_path, _ID)


def test_reading_a_corrupt_file_refuses_without_its_content(tmp_path: Path) -> None:
    (tmp_path / f"call-{_ID}.handoff.json").write_text("{not json secret-words")
    with pytest.raises(ValueError, match="is not readable") as failure:
        HandoffFile.read(tmp_path, _ID)
    assert "secret-words" not in str(failure.value)


def test_handoff_files_older_than_14_days_are_pruned_at_call_start(
    tmp_path: Path,
) -> None:
    old, fresh, trace = (
        tmp_path / "call-aaa.handoff.json",
        tmp_path / "call-bbb.handoff.json",
        tmp_path / "call-aaa.jsonl",
    )
    for path in (old, fresh, trace):
        path.write_text("{}")
    now = 1_800_000_000.0
    os.utime(old, (now - 15 * _DAY, now - 15 * _DAY))
    os.utime(fresh, (now - 13 * _DAY, now - 13 * _DAY))
    os.utime(trace, (now - 30 * _DAY, now - 30 * _DAY))
    HandoffFile.prune(tmp_path, now=now)
    assert not old.exists()
    assert fresh.exists()
    assert trace.exists()


def test_pruning_a_directory_that_does_not_exist_is_not_an_error(
    tmp_path: Path,
) -> None:
    HandoffFile.prune(tmp_path / "none", now=1.0)


def test_a_stale_file_that_cannot_be_deleted_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stuck, other = (
        tmp_path / "call-stuck.handoff.json",
        tmp_path / "call-other.handoff.json",
    )
    for path in (stuck, other):
        path.write_text("secret-content")
        os.utime(path, (1.0, 1.0))
    real = type(stuck).unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == stuck.name:
            raise PermissionError(13, "denied", str(self))
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(type(stuck), "unlink", unlink)
    HandoffFile.prune(tmp_path, now=1_800_000_000.0)
    assert stuck.exists()
    assert not other.exists()
    assert "call-stuck.handoff.json" in caplog.text
    assert "secret-content" not in caplog.text


def test_a_temp_file_a_crash_left_beside_the_handoff_is_pruned_after_14_days(
    tmp_path: Path,
) -> None:
    old = tmp_path / ".call-aaa.handoff.json.k3j9x2.tmp"
    fresh = tmp_path / ".call-bbb.handoff.json.p0q8w1.tmp"
    other = tmp_path / ".call-aaa.jsonl.z9y8x7.tmp"
    for path in (old, fresh, other):
        path.write_text("{}")
    now = 1_800_000_000.0
    os.utime(old, (now - 15 * _DAY, now - 15 * _DAY))
    os.utime(fresh, (now - 1 * _DAY, now - 1 * _DAY))
    os.utime(other, (now - 30 * _DAY, now - 30 * _DAY))
    HandoffFile.prune(tmp_path, now=now)
    assert not old.exists()
    assert fresh.exists()
    assert other.exists()  # Not a handoff temp file: another writer's.


def test_a_temp_file_that_cannot_be_deleted_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck = tmp_path / ".call-stuck.handoff.json.aaaaaa.tmp"
    other = tmp_path / ".call-other.handoff.json.bbbbbb.tmp"
    for path in (stuck, other):
        path.write_text("x")
        os.utime(path, (1.0, 1.0))
    real = type(stuck).unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == stuck.name:
            raise PermissionError(13, "Permission denied")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(type(stuck), "unlink", unlink)
    HandoffFile.prune(tmp_path, now=1_800_000_000.0)
    assert stuck.exists()
    assert not other.exists()

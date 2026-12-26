"""Tests for what the call says about the time the person was away."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.daemon.voice_call.departure_cursor import DepartureCursor
from punt_vox.daemon.voice_call.return_brief import AwayReport

from .fakes import payload

if TYPE_CHECKING:
    from pathlib import Path


def test_a_finished_result_past_the_cursor_is_reported_once_labelled(
    tmp_path: Path,
) -> None:
    path = tmp_path / "departure.json"
    path.write_text('{"worker": 1}')
    worker = payload("worker", last_assistant_message="Done.", result_seq=3)

    away, labels = AwayReport(DepartureCursor(path)).report([worker])

    assert away == "While you were away, the worker in repo finished: Done."
    assert labels == {"The worker in repo": "worker"}


def test_the_first_call_ever_reports_nothing_away(tmp_path: Path) -> None:
    worker = payload("worker", last_assistant_message="Done.", result_seq=3)
    cursor = DepartureCursor(tmp_path / "departure.json")
    assert AwayReport(cursor).report([worker]) == ("", {})


def test_a_report_field_that_is_not_an_integer_counts_as_zero() -> None:
    assert AwayReport.sequence(payload("w", worker_seq="x"), "worker_seq") == 0

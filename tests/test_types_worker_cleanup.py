"""The cleanup report crosses the wire and rejects malformed replies."""

from __future__ import annotations

import pytest

from punt_vox.core.types.worker_cleanup import CleanupReport


def test_no_problems_is_a_finished_cleanup() -> None:
    assert CleanupReport().finished()


def test_a_pending_report_says_cleanup_has_not_run() -> None:
    assert CleanupReport.pending().problems == ("startup cleanup has not run",)


def test_the_wire_form_round_trips() -> None:
    report = CleanupReport(("one", "two"))

    assert CleanupReport.from_wire(report.to_wire()) == report


def test_and_then_keeps_the_order_of_the_steps() -> None:
    both = CleanupReport(("first",)).and_then(CleanupReport(("second",)))

    assert both.problems == ("first", "second")


@pytest.mark.parametrize(
    "raw",
    [None, [], "text", {}, {"problems": "text"}, {"problems": ["ok", 3]}],
)
def test_a_malformed_reply_is_refused(raw: object) -> None:
    with pytest.raises(ValueError, match="worker cleanup reply"):
        CleanupReport.from_wire(raw)

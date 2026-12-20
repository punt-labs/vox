"""DiscardMode says which marker records a person's outcome and when the worker ran."""

from __future__ import annotations

import pytest

from punt_vox.daemon.workers.consent import DiscardMode


@pytest.mark.parametrize("outcome", ["skipped", "error"])
def test_an_automatic_outcome_is_recorded_under_the_discard_marker(
    outcome: str,
) -> None:
    assert DiscardMode.AUTOMATIC.marker(outcome) == f"discard_{outcome}"  # type: ignore[arg-type]


@pytest.mark.parametrize("mode", [DiscardMode.RETIRE, DiscardMode.FORCE])
@pytest.mark.parametrize("outcome", ["skipped", "error"])
def test_a_persons_outcome_is_recorded_under_the_retire_marker(
    mode: DiscardMode, outcome: str
) -> None:
    assert mode.marker(outcome) == f"retire_{outcome}"  # type: ignore[arg-type]


def test_only_an_automatic_discard_reads_a_failed_launch_as_never_run() -> None:
    failed = {"launch_error": "boom"}
    assert not DiscardMode.ran(DiscardMode.AUTOMATIC, failed)
    assert DiscardMode.ran(DiscardMode.RETIRE, failed)
    assert DiscardMode.ran(DiscardMode.FORCE, failed)


def test_a_worker_with_no_launch_error_ran_in_every_mode() -> None:
    for mode in DiscardMode:
        assert DiscardMode.ran(mode, {})

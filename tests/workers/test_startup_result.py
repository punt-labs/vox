"""The startup result carries the reconciled records and the cleanup report."""

from __future__ import annotations

import dataclasses

import pytest

from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.daemon.workers.startup_result import WorkerStartupResult


def test_the_result_keeps_what_startup_produced() -> None:
    report = CleanupReport(("a problem",))

    result = WorkerStartupResult([], {"w1"}, report)

    assert (result.records, result.unconfirmed, result.cleanup) == ([], {"w1"}, report)


def test_the_result_is_immutable() -> None:
    result = WorkerStartupResult([], set(), CleanupReport())

    field = "unconfirmed"
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(result, field, {"w1"})

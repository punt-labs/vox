"""The broker sweep names each shortfall without any path."""

from __future__ import annotations

from punt_vox.daemon.workers.broker_reaper import BrokerSweep


def test_a_clean_sweep_reports_a_finished_cleanup() -> None:
    assert BrokerSweep().report().finished()


def test_removal_failures_are_counted_with_their_distinct_reasons() -> None:
    sweep = BrokerSweep(failed=("OSError", "PermissionError", "OSError"))

    assert sweep.report().problems == (
        "3 abandoned brokers could not be removed (OSError, PermissionError)",
    )


def test_one_removal_failure_is_singular() -> None:
    assert BrokerSweep(failed=("OSError",)).report().problems == (
        "1 abandoned broker could not be removed (OSError)",
    )


def test_unprobed_owners_are_reported_apart_from_removal_failures() -> None:
    assert BrokerSweep(unprobed=2).report().problems == (
        "2 abandoned broker owner(s) could not be probed",
    )


def test_a_cut_off_scan_is_reported() -> None:
    assert BrokerSweep(cut_off=True).report().problems == (
        "abandoned broker scan was cut off by the cleanup budget",
    )

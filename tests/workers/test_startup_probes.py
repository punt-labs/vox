"""Startup command budgets propagate to concurrent probes."""

import pytest

from punt_vox.service.lifecycle import DaemonLifecycle
from punt_vox.voxd.workers.startup_probes import StartupProbes


def test_startup_command_budget_propagates_and_resets() -> None:
    assert StartupProbes.timeout(15.0) == 15.0
    timeouts = StartupProbes.run(
        lambda: StartupProbes.completed([15.0, 0.01], StartupProbes.timeout)
    )
    assert timeouts[0] == pytest.approx(StartupProbes.COMMAND_S)
    assert timeouts[1] == pytest.approx(0.01)
    assert StartupProbes.timeout(15.0) == 15.0


def test_recovery_and_cleanup_leave_the_daemon_start_deadline_a_margin() -> None:
    startup = StartupProbes.RECOVERY_BUDGET_S + StartupProbes.CLEANUP_BUDGET_S

    assert startup <= DaemonLifecycle.START_DEADLINE_S * 0.75
    assert StartupProbes.CLEANUP_BUDGET_S <= 5.0


def test_a_command_limit_fits_every_round_trip_of_one_orphan_removal() -> None:
    """Five tmux round trips and the pane-exit wait each take a whole limit."""
    steps = 6

    assert steps * StartupProbes.COMMAND_S <= StartupProbes.CLEANUP_BUDGET_S

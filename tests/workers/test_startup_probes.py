"""Startup command budgets propagate to concurrent probes."""

import pytest

from punt_vox.daemon.workers.startup_probes import StartupProbes


def test_startup_command_budget_propagates_and_resets() -> None:
    assert StartupProbes.timeout(15.0) == 15.0
    timeouts = StartupProbes.run(
        lambda: StartupProbes.completed([15.0, 0.01], StartupProbes.timeout)
    )
    assert timeouts[0] == pytest.approx(StartupProbes.COMMAND_S)
    assert timeouts[1] == pytest.approx(0.01)
    assert StartupProbes.timeout(15.0) == 15.0


def test_recovery_and_cleanup_delay_voxd_binding_its_port_under_six_seconds() -> None:
    """Every second of the tmux probes and cleanup delays voxd binding its port.

    The budgets bound that tmux work only; record loading runs outside them.
    """
    startup = StartupProbes.RECOVERY_BUDGET_S + StartupProbes.CLEANUP_BUDGET_S

    assert startup < 6.0
    assert StartupProbes.CLEANUP_BUDGET_S <= 5.0


def test_worker_startup_budgets_do_not_follow_the_daemon_start_deadline() -> None:
    """The worker budgets are their own values, not a share of the start wait.

    Raising the daemon's start deadline to cover a slow launchd relaunch must
    not lengthen how long a hung tmux delays voxd's startup.
    """
    assert pytest.approx(4.1) == StartupProbes.CLEANUP_BUDGET_S
    assert pytest.approx(4.1 / 6) == StartupProbes.COMMAND_S


def test_a_command_limit_fits_every_round_trip_of_one_orphan_removal() -> None:
    """Five tmux round trips and the pane-exit wait each take a whole limit."""
    steps = 6

    assert steps * StartupProbes.COMMAND_S <= StartupProbes.CLEANUP_BUDGET_S

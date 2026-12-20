"""The broker reaper removes only dead owners' private brokers within the deadline."""

from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING
from unittest.mock import patch

from punt_vox.daemon.workers.broker_reaper import BrokerReaper
from punt_vox.daemon.workers.environment import WorkerEnvironment
from punt_vox.daemon.workers.startup_probes import StartupProbes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NAMESPACE = "unit"


def _broker(tmp_path: Path, pid: int) -> Path:
    prefix = WorkerEnvironment.broker_prefix(NAMESPACE)
    broker = tmp_path / f"{prefix}{pid}-abcdefgh"
    broker.mkdir(mode=0o700)
    broker.chmod(0o700)
    return broker


def test_a_dead_owners_broker_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    broker = _broker(tmp_path, 4194999)

    sweep = BrokerReaper.run(NAMESPACE)

    assert not broker.exists()
    assert sweep.report().finished()


def test_a_live_owners_broker_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    broker = _broker(tmp_path, os.getpid())

    BrokerReaper.run(NAMESPACE)

    assert broker.exists()


def test_a_name_without_a_numeric_owner_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    prefix = WorkerEnvironment.broker_prefix(NAMESPACE)
    odd = tmp_path / f"{prefix}notapid-abcdefgh"
    odd.mkdir(mode=0o700)

    sweep = BrokerReaper.run(NAMESPACE)

    assert odd.exists()
    assert sweep.report().finished()


def test_an_exhausted_budget_skips_discovery_entirely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with patch(
        "punt_vox.daemon.workers.broker_reaper.Path.glob",
        side_effect=AssertionError("the temporary directory was enumerated"),
    ):
        sweep = StartupProbes.run(lambda: BrokerReaper.run(NAMESPACE), 0.0)

    assert sweep.cut_off

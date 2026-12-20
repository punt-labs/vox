"""Tests for DarwinProcessTable -- one process group read from a ps listing."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.workers.darwin_process_table import DarwinProcessTable

if TYPE_CHECKING:
    from collections.abc import Callable


def _listing(stdout: str, stderr: str = "") -> Callable[..., object]:
    def run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["/bin/ps"], 0, stdout, stderr)

    return run


def test_a_running_member_is_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _listing("  41 Ss\n  42 R+\n"))
    assert DarwinProcessTable(42).has_live_members(1.0)


def test_a_zombie_only_group_is_not_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _listing("  41 Ss\n  42 Z\n"))
    assert not DarwinProcessTable(42).has_live_members(1.0)


def test_another_group_does_not_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _listing("  420 R+\n"))
    assert not DarwinProcessTable(42).has_live_members(1.0)


def test_an_empty_listing_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _listing(""))
    with pytest.raises(RuntimeError, match="incomplete ps output"):
        DarwinProcessTable(42).has_live_members(1.0)


def test_a_listing_with_stderr_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _listing("  42 R+\n", "ps: warning"))
    with pytest.raises(RuntimeError, match="incomplete ps output"):
        DarwinProcessTable(42).has_live_members(1.0)

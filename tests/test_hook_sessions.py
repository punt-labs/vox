"""Managed hook session retention."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from punt_vox.voxd.hook_session_context import SessionContext
from punt_vox.voxd.hook_sessions import HookSessions

if TYPE_CHECKING:
    import pytest


def test_worker_context_only_ages_out_after_release() -> None:
    sessions = HookSessions()
    worker = SessionContext()
    sessions.remember("worker", worker, managed=True)
    for index in range(sessions.LIMIT + 1):
        sessions.remember(str(index), SessionContext(), managed=False)
    assert sessions.get("0") is None
    assert sessions.get("worker") is worker

    sessions.release("worker")
    for index in range(sessions.LIMIT):
        sessions.remember(f"next-{index}", SessionContext(), managed=False)
    assert sessions.get("worker") is None


def test_an_evicted_session_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    sessions = HookSessions()
    with caplog.at_level(logging.INFO):
        for index in range(sessions.LIMIT + 1):
            sessions.remember(f"session-{index:03d}", SessionContext(), managed=False)
    assert "session-000"[:8] in caplog.text
    assert "evicted" in caplog.text

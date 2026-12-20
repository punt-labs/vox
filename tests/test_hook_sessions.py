"""Managed hook session retention and the store that folds events into it."""

from __future__ import annotations

import logging

import pytest

from punt_vox.core.hook_context_event import MAX_SEQUENCE
from punt_vox.daemon.hook_session_context import SessionContext
from punt_vox.daemon.hook_sessions import HookContextStore, HookSessions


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


def _event(relay_seq: object) -> dict[str, object]:
    return {
        "session_id": "session",
        "hook_event_name": "SessionStart",
        "relay_seq": relay_seq,
    }


@pytest.mark.parametrize("relay_seq", [0, -1, MAX_SEQUENCE + 1, True, "1", None])
def test_an_event_without_a_valid_relay_sequence_is_refused(relay_seq: object) -> None:
    store = HookContextStore(clock=lambda: 0.0)
    with pytest.raises(ValueError, match="positive integer relay_seq"):
        store.ingest(_event(relay_seq))
    with pytest.raises(LookupError):
        store.snapshot("session")


@pytest.mark.parametrize("relay_seq", [1, MAX_SEQUENCE])
def test_an_event_at_either_end_of_the_sequence_range_is_kept(relay_seq: int) -> None:
    store = HookContextStore(clock=lambda: 0.0)
    store.ingest(_event(relay_seq))
    assert store.snapshot("session")

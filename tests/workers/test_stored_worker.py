"""Tests for :mod:`punt_vox.daemon.workers.stored_worker`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.workers.model import WorkerRecord
from punt_vox.daemon.workers.stored_worker import stored_worker_record


def _fields() -> dict[str, object]:
    return {
        "id": "w1",
        "provider": "tmux",
        "harness": "claude",
        "session": "s",
        "project": "/p",
        "worktree": "/w",
        "branch": "b",
        "task": "t",
        "state": "ready",
        "created_at": "2026-01-01T00:00:00Z",
        "last_report": {},
    }


def test_complete_fields_become_a_record() -> None:
    record = stored_worker_record(_fields())
    assert isinstance(record, WorkerRecord)
    assert (record.id, record.state) == ("w1", "ready")


def test_extra_listing_keys_are_dropped() -> None:
    record = stored_worker_record({**_fields(), "alive": True})
    assert record.id == "w1"


@pytest.mark.parametrize("key", sorted(_fields()))
def test_a_missing_field_is_refused(key: str) -> None:
    fields = _fields()
    del fields[key]
    with pytest.raises(ValueError, match="Invalid worker record"):
        stored_worker_record(fields)


def test_an_unknown_state_is_refused() -> None:
    with pytest.raises(ValueError, match="Invalid worker record"):
        stored_worker_record({**_fields(), "state": "bogus"})


def test_a_non_object_is_refused() -> None:
    with pytest.raises(ValueError, match="Invalid worker record"):
        stored_worker_record(["not", "a", "dict"])

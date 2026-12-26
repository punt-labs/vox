"""Tests for :mod:`punt_vox.daemon.voice_call.call_id`."""

from __future__ import annotations

from uuid import uuid4

import pytest

from punt_vox.daemon.voice_call.call_id import required_call_id


def test_a_named_id_is_returned() -> None:
    call_id = uuid4()
    assert required_call_id({"type": "call_stop", "call_id": str(call_id)}) == call_id


@pytest.mark.parametrize("kind", ["call_start", "call_stop", "call_handoff"])
def test_a_request_must_name_an_id(kind: str) -> None:
    with pytest.raises(ValueError, match=f"call_id is required for {kind}"):
        required_call_id({"type": kind})


@pytest.mark.parametrize("value", [42, "not-a-uuid", None])
def test_a_malformed_id_is_refused_not_ignored(value: object) -> None:
    with pytest.raises(ValueError, match="call_id must be a UUID string"):
        required_call_id({"type": "call_stop", "call_id": value})

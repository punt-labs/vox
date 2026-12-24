"""Tests for punt_vox.core.types.vibe_nudge -- the vibe_nudge request and reply."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest


def test_a_request_round_trips_with_its_root_normalized() -> None:
    request = NudgeRequest(repo="/work/a/", session="s", reset=True)
    assert request.fields() == {"repo": "/work/a", "session": "s", "reset": True}
    frame = JsonObject(request.fields(), "vibe_nudge")
    assert NudgeRequest.from_wire(frame) == NudgeRequest(
        repo="/work/a", session="s", reset=True
    )


def test_a_repo_that_is_not_absolute_is_refused() -> None:
    with pytest.raises(ValueError, match="absolute"):
        NudgeRequest(repo="work/a", session="s")


@pytest.mark.parametrize("session", ["", " ", "s" * 257])
def test_an_unusable_session_id_is_refused(session: str) -> None:
    with pytest.raises(ValueError, match="session_id"):
        NudgeRequest(repo="/work/a", session=session)


@pytest.mark.parametrize("error", [None, "read-only"])
def test_a_reply_round_trips(error: str | None) -> None:
    reply = NudgeReply(mode="auto", before=4, turns=0, due=True, error=error)
    wire = reply.to_wire()
    assert ("error" in wire) is (error is not None)
    assert NudgeReply.from_wire(JsonObject(wire, "vibe_nudge")) == reply


@pytest.mark.parametrize("missing", ["mode", "before", "turns", "due"])
def test_a_reply_missing_a_field_is_refused(missing: str) -> None:
    wire = NudgeReply(mode="auto", before=0, turns=1).to_wire()
    del wire[missing]
    with pytest.raises(ValueError, match=missing):
        NudgeReply.from_wire(JsonObject(wire, "vibe_nudge"))

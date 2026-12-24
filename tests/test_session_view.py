"""Tests for punt_vox.core.types.session_view -- what a session goes by, on the wire."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.core.vibe_state import VibeState


@pytest.mark.parametrize("session", [None, "s"])
def test_request_round_trip(session: str | None) -> None:
    request = ViewRequest(repo="/work/repo", session=session)
    assert ("session" in request.fields()) is (session is not None)
    assert ViewRequest.from_wire(JsonObject.coerce(request.fields(), "v")) == request


@pytest.mark.parametrize(("repo", "session"), [("repo", None), ("/work/repo", " ")])
def test_request_refuses_an_unusable_repo_or_session(
    repo: str, session: str | None
) -> None:
    with pytest.raises(ValueError, match=r"."):
        ViewRequest(repo=repo, session=session)


@pytest.mark.parametrize(
    "view",
    [
        SessionView(),
        SessionView("c", "n", VibeState("manual", "calm", "[calm]"), "vox", False, "f"),
    ],
)
def test_view_round_trip(view: SessionView) -> None:
    assert SessionView.from_wire(JsonObject.coerce(view.to_wire(), "v")) == view

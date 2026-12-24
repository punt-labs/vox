"""Tests for punt_vox.core.vibe_state -- a whole vibe and what a change makes of it."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.vibe import VibeChange
from punt_vox.core.vibe_state import VibeState

_CALM = VibeState("manual", "calm", "[calm]")


@pytest.mark.parametrize(
    ("change", "after"),
    [
        (VibeChange(mode="off"), VibeState("off")),
        (VibeChange(mode="auto"), VibeState("auto")),
        (VibeChange(mood="sad"), VibeState("manual", "sad")),
        (VibeChange(tags="[sigh]"), VibeState("manual", "calm", "[sigh]")),
        (VibeChange.from_cli("glad"), VibeState("manual", "glad", "[glad]")),
    ],
)
def test_a_change_keeps_what_it_leaves_out(
    change: VibeChange, after: VibeState
) -> None:
    assert _CALM.after(change) == after


@pytest.mark.parametrize("vibe", [_CALM, VibeState("off"), VibeState()])
def test_wire_round_trip(vibe: VibeState) -> None:
    assert VibeState.from_wire(JsonObject.coerce(vibe.to_wire(), "vibe")) == vibe


def test_an_unknown_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="loud"):
        VibeState.from_wire(JsonObject.coerce({"mode": "loud"}, "vibe"))

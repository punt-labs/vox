"""Tests for punt_vox.core.vibe_cadence -- every Nth auto prompt is due a reminder."""

from __future__ import annotations

import pytest

from punt_vox.core.types.vibe_nudge import NudgeReply
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.core.vibe_cadence import DEFAULT_THRESHOLD, VibeCadence


def _held(mode: str, **fields: str) -> VoxConfig:
    """Return the settings of an audible session, unless *fields* mute it."""
    return VoxConfig.from_fields(
        {"notify": "y", "speak": "y", "vibe_mode": mode, **fields},
        repo_name=None,
        source="test",
    )


@pytest.mark.parametrize("mode", ["manual", "off"])
def test_outside_auto_the_count_stands_still(mode: str) -> None:
    step = VibeCadence(threshold=1).advance(_held(mode), 3)
    assert step == NudgeReply(mode=mode, before=3, turns=3)


def test_the_reminder_lands_on_the_nth_auto_prompt_and_not_before() -> None:
    cadence = VibeCadence()
    turns = 0
    for prompt in range(1, DEFAULT_THRESHOLD):
        step = cadence.advance(_held("auto"), turns)
        assert (step.turns, step.due) == (prompt, False)
        turns = step.turns
    fired = cadence.advance(_held("auto"), turns)
    assert fired == NudgeReply(
        mode="auto", before=DEFAULT_THRESHOLD - 1, turns=0, due=True
    )


def test_a_threshold_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="threshold must be at least 1"):
        VibeCadence(threshold=0)


@pytest.mark.parametrize("mode", ["auto", "manual", "off"])
def test_a_reset_starts_over_in_any_mode_with_no_reminder(mode: str) -> None:
    step = VibeCadence().advance(_held(mode), DEFAULT_THRESHOLD - 1, reset=True)
    assert step == NudgeReply(mode=mode, before=DEFAULT_THRESHOLD - 1, turns=0)


@pytest.mark.parametrize("muted", ["notify", "speak"])
def test_a_muted_session_counts_nothing_but_still_starts_over(muted: str) -> None:
    held = _held("auto", **{muted: "n"})
    last = DEFAULT_THRESHOLD - 1
    still = NudgeReply("auto", last, last)
    assert VibeCadence().advance(held, last) == still
    assert VibeCadence().advance(held, last, reset=True).turns == 0

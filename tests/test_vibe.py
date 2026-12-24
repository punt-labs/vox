"""Tests for punt_vox.core.vibe -- VibeChange resolution rules."""

from __future__ import annotations

import pytest

from punt_vox.core.vibe import VALID_VIBE_MODES, VibeChange


class TestVibeChangeResolve:
    """VibeChange.resolve maps a request to authoritative config updates."""

    def test_manual_mood_and_tags(self) -> None:
        updates = VibeChange(mood="excited", tags="[excited]", mode="manual").resolve()
        assert updates == {
            "vibe": "excited",
            "vibe_tags": "[excited]",
            "vibe_mode": "manual",
            "vibe_nudge_turns": "0",
        }

    def test_mood_without_tags_clears_stale_tags(self) -> None:
        # A new mood with no tags resets vibe_tags so a prior vibe's
        # expressive tags never keep coloring the new mood text.
        assert VibeChange(mood="calm", tags=None, mode=None).resolve() == {
            "vibe": "calm",
            "vibe_tags": "",
        }

    def test_manual_mood_without_tags_clears_stale_tags(self) -> None:
        updates = VibeChange(mood="calm", tags=None, mode="manual").resolve()
        assert updates["vibe"] == "calm"
        assert updates["vibe_tags"] == ""

    def test_manual_mood_with_tags_records_tags(self) -> None:
        updates = VibeChange(mood="calm", tags="[calm]", mode="manual").resolve()
        assert updates["vibe"] == "calm"
        assert updates["vibe_tags"] == "[calm]"

    def test_manual_tags_only_updates_only_tags(self) -> None:
        # Setting tags without a mood touches vibe_tags alone -- no vibe key.
        updates = VibeChange(mood=None, tags="[x]", mode="manual").resolve()
        assert "vibe" not in updates
        assert updates["vibe_tags"] == "[x]"

    def test_tags_only_without_mode_leaves_cadence(self) -> None:
        # No mode change means the cadence counter is untouched.
        updates = VibeChange(mood=None, tags="[warm]", mode=None).resolve()
        assert updates == {"vibe_tags": "[warm]"}

    def test_auto_resets_whole_cluster(self) -> None:
        # /vibe auto: mood + tags cleared, mode set, cadence reset.
        updates = VibeChange(mood=None, tags="", mode="auto").resolve()
        assert updates == {
            "vibe": "",
            "vibe_tags": "",
            "vibe_mode": "auto",
            "vibe_nudge_turns": "0",
        }

    def test_auto_ignores_supplied_mood(self) -> None:
        # A mood passed alongside auto is dropped -- auto means automatic.
        updates = VibeChange(mood="sad", tags=None, mode="auto").resolve()
        assert updates["vibe"] == ""
        assert updates["vibe_mode"] == "auto"

    def test_off_resets_whole_cluster(self) -> None:
        updates = VibeChange(mood=None, tags="", mode="off").resolve()
        assert updates["vibe"] == ""
        assert updates["vibe_tags"] == ""
        assert updates["vibe_mode"] == "off"

    def test_a_change_naming_nothing_raises(self) -> None:
        with pytest.raises(ValueError, match="at least one of"):
            VibeChange(mood=None, tags=None, mode=None).resolve()

    def test_invalid_mode_raises(self) -> None:
        with pytest.raises(ValueError, match="Invalid mode"):
            VibeChange(mood=None, tags=None, mode="sideways").resolve()

    def test_valid_modes_constant(self) -> None:
        assert frozenset({"auto", "manual", "off"}) == VALID_VIBE_MODES

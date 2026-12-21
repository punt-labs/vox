"""Tests for VoiceTuning: the four optional ElevenLabs voice settings."""

from __future__ import annotations

import pytest

from punt_vox.core.types.voice_tuning import VoiceTuning


def test_a_tuning_with_nothing_set_has_no_wire_fields() -> None:
    assert VoiceTuning().wire() == {}


def test_wire_carries_only_the_settings_that_are_set() -> None:
    tuning = VoiceTuning(stability=0.0, speaker_boost=False)

    assert tuning.wire() == {"stability": 0.0, "speaker_boost": False}


@pytest.mark.parametrize("name", ["stability", "similarity", "style"])
@pytest.mark.parametrize("value", [-0.1, 1.01])
def test_an_out_of_range_setting_is_refused_by_name(name: str, value: float) -> None:
    options: dict[str, object] = {
        "stability": None,
        "similarity": None,
        "style": None,
        "speaker_boost": None,
        name: value,
    }
    with pytest.raises(ValueError, match=name):
        VoiceTuning.from_options(options).validate()


def test_the_range_bounds_are_accepted() -> None:
    VoiceTuning(stability=0.0, similarity=1.0, style=0.5).validate()


def test_from_options_takes_the_four_keys_and_leaves_the_rest() -> None:
    options: dict[str, object] = {
        "voice": "roger",
        "stability": 0.4,
        "similarity": None,
        "style": 0.2,
        "speaker_boost": True,
    }

    assert VoiceTuning.from_options(options) == VoiceTuning(0.4, None, 0.2, True)
    assert options == {"voice": "roger"}


def test_from_options_without_a_key_is_a_key_error() -> None:
    with pytest.raises(KeyError):
        VoiceTuning.from_options({"stability": 0.4})

"""Tests for the playback ``Mode``: off or playing, and nothing about creation."""

from __future__ import annotations

from punt_vox.core.types.programs import Mode


def test_mode_is_playback_only() -> None:
    assert {mode.value for mode in Mode} == {"off", "playing"}


def test_wire_value_round_trips() -> None:
    assert Mode("playing") is Mode.PLAYING

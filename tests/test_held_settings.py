"""Tests for punt_vox.client.held_settings -- which waiting requests still matter."""

from __future__ import annotations

from punt_vox.client.held_settings import HeldSettings
from punt_vox.core.types.session_settings import SettingsRequest
from punt_vox.core.vibe import VibeChange

_REPO = "/work/repo"


def _vibe(change: VibeChange, repo: str = _REPO) -> SettingsRequest:
    return SettingsRequest(repo=repo, vibe=change)


_AUTO = _vibe(VibeChange(mode="auto"))
_MOOD = _vibe(VibeChange(mood="calm"))
_TAGS = _vibe(VibeChange(tags="[warm]"))
_MUTE = SettingsRequest(repo=_REPO, speak="n")


def _held(*requests: SettingsRequest) -> HeldSettings:
    held = HeldSettings()
    for request in requests:
        held.add(request)
    return held


def test_a_mood_does_not_replace_the_mode_chosen_before_it() -> None:
    assert _held(_AUTO, _MOOD).snapshot() == (_AUTO, _MOOD)


def test_a_mode_that_clears_the_vibe_replaces_the_mood_and_tags_before_it() -> None:
    assert _held(_MOOD, _TAGS, _AUTO).snapshot() == (_AUTO,)


def test_a_mood_replaces_tags_set_before_it_because_it_clears_them() -> None:
    assert _held(_TAGS, _MOOD).snapshot() == (_MOOD,)


def test_settings_that_share_no_field_do_not_replace_each_other() -> None:
    assert _held(_MOOD, _MUTE).snapshot() == (_MOOD, _MUTE)


def test_a_change_to_another_repo_replaces_nothing() -> None:
    other = _vibe(VibeChange(mode="off"), repo="/work/other")
    assert _held(_AUTO, other).snapshot() == (_AUTO, other)


def test_a_newer_request_lands_after_the_ones_it_does_not_overwrite() -> None:
    assert _held(_AUTO, _TAGS, _MUTE).before(_MOOD) == (_AUTO, _MUTE)


def test_discard_drops_one_request_and_settle_drops_what_it_overwrites() -> None:
    held = _held(_AUTO, _MOOD, _MUTE)
    held.discard(_MUTE)
    assert held.snapshot() == (_AUTO, _MOOD)
    held.settle(_vibe(VibeChange(mode="off")))
    assert len(held) == 0

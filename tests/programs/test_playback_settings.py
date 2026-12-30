"""Tests for ``PlaybackSettings`` and the messages that change them."""

from __future__ import annotations

import json

import pytest

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingChange,
    SettingsRequest,
)
from punt_vox.core.types.programs.wire import JsonObject


def _over_the_wire(record: dict[str, object]) -> JsonObject:
    return JsonObject.parse(json.dumps(record), "message")


def test_a_program_plays_in_order_once_at_its_own_speed_by_default() -> None:
    assert PlaybackSettings() == PlaybackSettings(
        shuffle=False, repeat=False, speed=1.0
    )


def test_the_speeds_run_from_1_to_1_5_in_steps_of_0_05() -> None:
    shown = [f"{speed:.2f}" for speed in PlaybackSettings.SPEEDS]

    assert shown == [
        "1.00", "1.05", "1.10", "1.15", "1.20", "1.25",
        "1.30", "1.35", "1.40", "1.45", "1.50",
    ]  # fmt: skip


@pytest.mark.parametrize("speed", [0.95, 1.02, 1.55, 0.0, float("nan")])
def test_a_speed_off_the_steps_is_refused(speed: float) -> None:
    with pytest.raises(ValueError, match=r"speed must be 1\.00 to 1\.50"):
        PlaybackSettings(speed=speed)


@pytest.mark.parametrize("speed", [1.0, 1.1, 1.15, 1.35, 1.5])
def test_a_speed_typed_as_people_type_it_is_a_step(speed: float) -> None:
    assert PlaybackSettings(speed=speed).speed == speed


def test_faster_and_slower_move_one_step() -> None:
    settings = PlaybackSettings(speed=1.2)

    assert (settings.slower, settings.faster) == (1.15, 1.25)


def test_faster_and_slower_stop_at_the_ends() -> None:
    assert PlaybackSettings(speed=1.0).slower == 1.0
    assert PlaybackSettings(speed=1.5).faster == 1.5


@pytest.mark.parametrize("warning", [None, "a restart may undo this"])
def test_a_change_round_trips(warning: str | None) -> None:
    change = SettingChange(PlaybackSettings(True, False, 1.25), warning)

    assert SettingChange.from_wire(_over_the_wire(change.to_dict())) == change


def test_a_whole_speed_off_the_wire_is_a_speed() -> None:
    """A client may write 1 for 1.0."""
    record: dict[str, object] = {"shuffle": False, "repeat": True, "speed": 1}

    settings = PlaybackSettings.from_wire(_over_the_wire(record))

    assert settings == PlaybackSettings(repeat=True)


@pytest.mark.parametrize(
    "request_",
    [
        SettingsRequest(Format.PLAYLIST),
        SettingsRequest(Format.AUDIOBOOK, speed=1.5),
        SettingsRequest(Format.PODCAST, shuffle=False, repeat=True, speed=1.0),
    ],
)
def test_a_request_round_trips(request_: SettingsRequest) -> None:
    record = request_.wire_fields()

    assert SettingsRequest.from_wire(_over_the_wire(record)) == request_


def test_a_request_sends_only_what_it_changes_and_off_is_a_change() -> None:
    request = SettingsRequest(Format.PLAYLIST, shuffle=False)

    assert request.wire_fields() == {"kind": "playlist", "shuffle": False}


def test_a_request_for_a_kind_nobody_knows_is_refused() -> None:
    with pytest.raises(ValueError, match="film"):
        SettingsRequest.from_wire(_over_the_wire({"kind": "film"}))


def test_a_request_changes_what_it_names_and_leaves_the_rest() -> None:
    before = PlaybackSettings(shuffle=True, repeat=True, speed=1.2)

    after = SettingsRequest(Format.PLAYLIST, shuffle=False).applied_to(before)

    assert after == PlaybackSettings(shuffle=False, repeat=True, speed=1.2)


def test_two_requests_make_one_in_which_the_last_value_named_wins() -> None:
    first = SettingsRequest(Format.PLAYLIST, shuffle=True, speed=1.2)
    later = SettingsRequest(Format.PLAYLIST, shuffle=False, repeat=True)

    assert first.followed_by(later) == SettingsRequest(
        Format.PLAYLIST, shuffle=False, repeat=True, speed=1.2
    )


def test_only_a_request_that_names_nothing_is_a_question() -> None:
    assert SettingsRequest(Format.PLAYLIST).is_question
    assert not SettingsRequest(Format.PLAYLIST, shuffle=False).is_question


def test_each_setting_is_named_and_worded_for_people() -> None:
    assert PlaybackSettings().labels == {
        "shuffle": "Shuffle: Off",
        "repeat": "Repeat: Off",
        "speed": "Speed: 1.0x",
    }
    chosen = PlaybackSettings(shuffle=True, repeat=True, speed=1.25)
    assert [*chosen.labels.values()] == ["Shuffle: On", "Repeat: On", "Speed: 1.25x"]


@pytest.mark.parametrize(
    ("speed", "label"),
    [(1, "1.0x"), (1.0, "1.0x"), (1.05, "1.05x"), (1.1, "1.1x"), (1.25, "1.25x")],
)
def test_a_speed_reads_with_one_decimal_or_two(speed: float, label: str) -> None:
    assert PlaybackSettings(speed=speed).speed_label == label

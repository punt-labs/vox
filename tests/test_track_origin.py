"""Tests for ``TrackOrigin`` -- the record of how one track was made."""

from __future__ import annotations

import json

import pytest

from punt_vox.core.types.programs.track_origin import BasedOn, TrackOrigin
from punt_vox.core.types.programs.wire import JsonObject

_SOURCE = BasedOn("1a2b3c", "Dawn Patrol", 3, "First Light")
_WHOLE = TrackOrigin(
    base_prompt="warm analog synthwave",
    style="synthwave",
    mood="calm",
    model="music_v1",
    date="2026-12-31T16:54:00Z",
    user_request="something like Dawn Patrol,\nbut slower / 夜",
    based_on=_SOURCE,
)


def _over_the_wire(origin: TrackOrigin) -> TrackOrigin:
    text = json.dumps(origin.to_wire())
    return TrackOrigin.from_wire(JsonObject.parse(text, "origin"))


@pytest.mark.parametrize(
    "origin",
    [
        _WHOLE,
        TrackOrigin(),
        TrackOrigin(based_on=BasedOn("1a2b3c", "Dawn Patrol")),
        TrackOrigin(based_on=BasedOn("1a2b3c", "Dawn Patrol", 3)),
    ],
)
def test_a_record_survives_the_wire(origin: TrackOrigin) -> None:
    assert _over_the_wire(origin) == origin


def test_what_is_not_known_is_left_out_of_the_wire() -> None:
    assert TrackOrigin().to_wire() == {}
    assert TrackOrigin(model="m", based_on=BasedOn("1a2b3c")).to_wire() == {
        "model": "m",
        "based_on": {"id": "1a2b3c"},
    }


def test_a_record_with_any_field_is_known() -> None:
    assert not TrackOrigin().is_known
    assert TrackOrigin(model="music_v1").is_known
    assert TrackOrigin(based_on=_SOURCE).is_known


def test_the_record_as_text_has_the_base_prompt_last() -> None:
    assert _WHOLE.display_lines() == (
        "request: something like Dawn Patrol,\nbut slower / 夜",
        'based on: Dawn Patrol (1a2b3c), track 3 "First Light"',
        "style: synthwave",
        "mood: calm",
        "model: music_v1",
        "date: 2026-12-31T16:54:00Z",
        "base prompt: warm analog synthwave",
    )


@pytest.mark.parametrize(
    ("source", "shown"),
    [
        (BasedOn("1a2b3c", "Dawn Patrol"), "Dawn Patrol (1a2b3c)"),
        (BasedOn("1a2b3c", "Dawn Patrol", 3), "Dawn Patrol (1a2b3c), track 3"),
        (BasedOn("1a2b3c"), "1a2b3c"),
    ],
)
def test_a_source_is_shown_with_what_is_known_of_it(
    source: BasedOn, shown: str
) -> None:
    assert source.display() == shown


def test_what_is_not_known_has_no_line() -> None:
    assert TrackOrigin().display_lines() == ()

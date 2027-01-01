"""Tests for the replay request value objects (types_programs/control.py)."""

from __future__ import annotations

import json

import pytest

from punt_vox.core.types.programs.control import (
    CommandOutcome,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.track_origin import NO_SOURCE, BasedOn


def test_playing_names_the_album_and_its_style_and_is_applied() -> None:
    outcome = CommandOutcome.playing("focus-beats", "trance")
    assert (outcome.applied, outcome.message) == (True, "Playing focus-beats.")
    assert outcome.display("radio mode — full crate") == "Playing focus-beats."
    assert outcome.to_dict()["style"] == "trance"


def test_an_outcome_without_a_style_names_none() -> None:
    assert "style" not in CommandOutcome.ok("done").to_dict()


def test_no_program_is_the_bare_play() -> None:
    request = SelectionRequest(None, 2)
    assert request.is_empty
    assert request.wire_fields() == {"part": 2}


def test_a_blank_program_is_not_the_bare_play() -> None:
    with pytest.raises(ValueError, match="the program is blank"):
        SelectionRequest("  ", 2)


def test_a_program_is_trimmed() -> None:
    request = SelectionRequest(" focus-beats ")
    assert (request.program, request.is_empty) == ("focus-beats", False)


_PROMPTS = PromptSet("warm synthwave", ())
_SOURCE = BasedOn("1a2b3c", "Dawn Patrol", 3, "First Light")


def test_a_request_is_trimmed_and_a_blank_one_is_absent() -> None:
    told = StartRequest(prompts=_PROMPTS, user_request="  slower,\nplease ")
    assert told.user_request == "slower,\nplease"
    blank = StartRequest(prompts=_PROMPTS, user_request=" \n ")
    assert "user_request" not in blank.wire_fields()


def test_a_source_goes_over_the_wire() -> None:
    request = StartRequest(
        prompts=_PROMPTS, user_request="slower", based_on=" 1a2b3c ", based_on_track=3
    )
    assert request.wire_fields()["based_on"] == "1a2b3c"
    assert StartRequest.from_wire(request.wire_fields()) == request


def test_a_blank_source_is_refused() -> None:
    with pytest.raises(ValueError, match="based_on is blank"):
        StartRequest(prompts=_PROMPTS, based_on=" ")


def test_a_source_track_needs_its_album() -> None:
    with pytest.raises(ValueError, match="based_on_track needs based_on"):
        StartRequest(prompts=_PROMPTS, based_on_track=3)


@pytest.mark.parametrize("bad", ["slow\0er", "slow \ud83d"])
@pytest.mark.parametrize(
    "where", ["user_request", "base_prompt", "variation 2", "style", "vibe", "title"]
)
def test_text_that_a_file_cannot_keep_is_refused(where: str, bad: str) -> None:
    texts = {where: bad}
    variations = ("a", texts.get("variation 2", "b"))
    with pytest.raises(ValueError, match=where):
        StartRequest(
            style=texts.get("style"),
            vibe=texts.get("vibe"),
            name=texts.get("title"),
            prompts=PromptSet(texts.get("base_prompt", "pads"), variations),
            user_request=texts.get("user_request"),
        )


@pytest.mark.parametrize("key", ["based_on", "based_on_track"])
def test_a_source_is_an_option_and_no_key_of_a_script(key: str) -> None:
    option = f"--{key.replace('_', '-')}"
    with pytest.raises(ValueError, match=f"use the option {option}$"):
        StartRequest.from_script({"base_prompt": "pads", key: "x"})


def test_a_script_has_the_request_of_the_user() -> None:
    script = {"base_prompt": "pads", "user_request": "slower"}
    assert StartRequest.from_script(script).user_request == "slower"


def _started(
    user_request: str = "",
    based_on: BasedOn = NO_SOURCE,
    tracks: tuple[int, ...] = (1,),
) -> CommandOutcome:
    return CommandOutcome(
        applied=True,
        message="",
        started=tracks,
        album="Night Drive",
        album_id="861695",
        user_request=user_request,
        based_on=based_on,
    )


def test_a_long_request_leaves_the_source_in_the_preview() -> None:
    """An agent is told to check the source, and sees 2,000 characters."""
    record = _started("w" * 2_500, _SOURCE).to_dict()
    assert "First Light" in json.dumps(record, indent=2)[:2_000]


def test_a_reply_ends_with_what_was_recorded() -> None:
    record = _started("slower", _SOURCE).to_dict({"note": "no vibe"})
    assert list(record)[-3:] == ["note", "based_on", "user_request"]
    assert record["based_on"] == {
        "id": "1a2b3c",
        "album": "Dawn Patrol",
        "track": 3,
        "title": "First Light",
    }


_ASKED = StartRequest(vibe="calm", prompts=_PROMPTS, user_request="slower")
_BASED = StartRequest(vibe="calm", prompts=_PROMPTS, based_on="1a2b3c")
_PLAIN = StartRequest(vibe="calm", prompts=_PROMPTS)


@pytest.mark.parametrize(
    ("request_", "outcome", "warns"),
    [
        (_ASKED, _started(), True),
        (_BASED, _started(), True),
        (_ASKED, _started("slower"), False),
        (_BASED, _started(based_on=_SOURCE), False),
        (_ASKED, _started(tracks=()), False),
        (_PLAIN, _started(), False),
    ],
)
def test_a_voxd_that_recorded_nothing_is_named(
    request_: StartRequest, outcome: CommandOutcome, *, warns: bool
) -> None:
    notes = request_.notes(outcome)
    assert ("warning" in notes) is warns
    if warns:
        assert "upgrade voxd and restart it" in notes["warning"]

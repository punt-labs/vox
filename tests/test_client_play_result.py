"""PlayResult decodes whether voxd played a chime or recording, or a call dropped it."""

from __future__ import annotations

from punt_vox.client.play_result import PlayResult


def test_a_done_frame_with_no_drop_decodes_as_played() -> None:
    assert PlayResult.from_terminal({"type": "done"}).dropped is None


def test_a_done_frame_naming_the_call_decodes_as_dropped() -> None:
    frame = {"type": "done", "dropped": "voice_call"}
    assert PlayResult.from_terminal(frame).dropped == "voice_call"


def test_no_frame_at_all_decodes_as_played() -> None:
    assert PlayResult.from_terminal({}).dropped is None


def test_a_dropped_field_that_is_not_text_is_ignored() -> None:
    assert PlayResult.from_terminal({"dropped": True}).dropped is None


def test_played_fields_name_the_recording() -> None:
    assert PlayResult().played_fields("take.mp3") == {"played": "take.mp3"}


def test_dropped_fields_say_it_was_not_played() -> None:
    assert PlayResult(dropped="voice_call").played_fields("take.mp3") == {
        "played": False,
        "dropped": "voice_call",
        "message": PlayResult.NOT_PLAYED,
    }


def test_shown_names_the_recording_when_it_played() -> None:
    assert "take.mp3" in PlayResult().shown("take.mp3")


def test_shown_says_it_was_not_played_when_dropped() -> None:
    assert PlayResult(dropped="voice_call").shown("take.mp3") == PlayResult.NOT_PLAYED


def test_the_not_played_notice_does_not_claim_the_call_is_still_live() -> None:
    assert "live" not in PlayResult.NOT_PLAYED


def test_a_queued_frame_decodes_as_accepted_not_yet_played() -> None:
    result = PlayResult.from_terminal({"type": "queued"})
    assert result.queued
    assert result.dropped is None


def test_a_playing_frame_is_not_queued() -> None:
    assert not PlayResult.from_terminal({"type": "playing"}).queued

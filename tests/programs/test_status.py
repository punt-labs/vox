"""Tests for the format-spanning ``ProgramStatus`` playback surface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from punt_vox.core.types.programs import Mode, ProgramName, ProgramStatus
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.types.programs.wire import JsonObject


def _playing(name: str = "ambient_techno", of: int = 12) -> ProgramStatus:
    return ProgramStatus.radio(ProgramName(name), NowPlaying(index=1, of=of))


def _headline(status: ProgramStatus) -> str:
    """Return the first line of the summary, above the settings."""
    return status.summary().splitlines()[0]


def test_idle_has_no_name() -> None:
    status = ProgramStatus.idle()
    assert (status.name, status.mode, status.now_playing) == (None, Mode.OFF, None)


def test_is_playing_is_the_audible_gate() -> None:
    assert (ProgramStatus.idle().is_playing, _playing().is_playing) == (False, True)


def test_a_selection_with_no_track_playing_is_not_playing() -> None:
    # An emptied selection keeps its name and mode, but no track plays.
    assert ProgramStatus.radio(ProgramName("radio"), None).is_playing is False


def test_status_carries_nothing_of_creation() -> None:
    record = _playing().to_dict()
    assert {"generation", "failed_parts"}.isdisjoint(record)


@pytest.mark.parametrize("build", [ProgramStatus.idle, _playing])
def test_wire_round_trips(build: Callable[[], ProgramStatus]) -> None:
    original = build()
    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))
    assert restored == original


def test_playback_error_surfaces_and_round_trips() -> None:
    """A player spawn fault reaches a client via status, not a log."""
    fault = PlaybackFault(
        part_index=2,
        reason="afplay: No such file or directory",
        kind=PlaybackFaultKind.PLAYER_UNAVAILABLE,
    )
    original = ProgramStatus.radio(ProgramName("x"), NowPlaying(1, 2), fault)

    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))

    assert restored.playback_error == fault


def test_a_call_hold_and_a_track_off_the_album_round_trip() -> None:
    status = ProgramStatus.radio(ProgramName("x"), None)
    original = replace(status, paused=True, call_held=True, unlisted=True)
    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))
    assert restored == original


def test_a_track_off_the_album_is_still_playing() -> None:
    status = ProgramStatus.radio(ProgramName("x"), None)
    assert replace(status, unlisted=True).is_playing is True


def test_healthy_player_has_no_playback_error() -> None:
    assert _playing().to_dict()["playback_error"] is None


def test_now_playing_renders_its_own_transport_phrase() -> None:
    assert NowPlaying(index=2, of=5).position(paused=False) == "playing 2 of 5"
    assert NowPlaying(index=2, of=5).position(paused=True) == "paused 2 of 5"


def test_summary_of_an_idle_daemon_says_nothing_is_playing() -> None:
    assert _headline(ProgramStatus.idle()) == "Nothing playing."


def test_summary_names_the_program_and_its_position() -> None:
    summary = _headline(_playing(of=1))
    assert summary == "ambient_techno [music] — playing 1 of 1"


def test_summary_calls_the_program_by_its_title() -> None:
    """The handle finds the album; a person reads the title."""
    titled = replace(_playing(of=1), title="Hard-Won Calm")
    assert _headline(titled) == "Hard-Won Calm [music] — playing 1 of 1"
    assert ProgramStatus.from_wire(JsonObject(titled.to_dict(), "program")) == titled
    assert titled.to_dict()["name"] == "ambient_techno"


def test_summary_says_paused_for_a_suspended_source() -> None:
    """A held source must not read as "playing" -- it has stopped advancing."""
    summary = _headline(replace(_playing(), paused=True))
    assert "paused 1 of 12" in summary


def test_summary_of_a_named_source_with_no_cursor_reports_stopped() -> None:
    summary = _headline(ProgramStatus.radio(ProgramName("saved"), None))
    assert summary.endswith("stopped")


# None: the track has left its album, so it has no place there.
def _held(now: NowPlaying | None, *, by_call: bool) -> ProgramStatus:
    """Return an album played in order, held on a track that cannot be played."""
    fault = PlaybackFault(1, "no such file", PlaybackFaultKind.TRACK_ERROR)
    status = ProgramStatus.radio(ProgramName("x"), now, fault)
    has_next = now is None or now.index < now.of
    return replace(
        status, paused=True, call_held=by_call, unlisted=now is None, has_next=has_next
    )


@pytest.mark.parametrize(
    ("now", "settings", "has_next", "way_out"),
    [
        (
            NowPlaying(1, 1),
            PlaybackSettings(repeat=True),
            True,
            "resume tries it again",
        ),
        (
            NowPlaying(3, 3),
            PlaybackSettings(repeat=True),
            True,
            "resume, next or previous moves on",
        ),
        (
            NowPlaying(3, 3),
            PlaybackSettings(shuffle=True),
            True,
            "resume or next moves on",
        ),
        (
            NowPlaying(1, 3),
            PlaybackSettings(shuffle=True),
            False,
            "resume stops playback",
        ),
    ],
)
def test_the_way_out_of_a_held_track_follows_shuffle_and_repeat(
    now: NowPlaying, settings: PlaybackSettings, *, has_next: bool, way_out: str
) -> None:
    held = replace(_held(now, by_call=False), settings=settings, has_next=has_next)
    assert _headline(held).endswith(f"; {way_out}")


@pytest.mark.parametrize(
    ("now", "by_call", "way_out"),
    [
        (NowPlaying(1, 1), False, "; resume stops playback"),
        (NowPlaying(1, 1), True, ""),
        (NowPlaying(1, 3), False, "; resume or next moves on"),
        (NowPlaying(1, 3), True, "; next moves on"),
        (NowPlaying(2, 3), False, "; resume, next or previous moves on"),
        (NowPlaying(2, 3), True, "; next or previous moves on"),
        (NowPlaying(3, 3), False, "; previous moves on"),
        (NowPlaying(3, 3), True, "; previous moves on"),
        (None, False, ""),
        (None, True, ""),
    ],
)
def test_summary_of_a_held_unplayable_track_says_why_and_the_way_out(
    now: NowPlaying | None, by_call: bool, way_out: str
) -> None:
    place = (
        "on a track no longer in the album"
        if now is None
        else f"{now.index} of {now.of}"
    )
    assert _headline(_held(now, by_call=by_call)) == (
        f"x [music] — paused {place}: "
        f"this track cannot be played (no such file){way_out}"
    )


def test_summary_of_a_playing_program_names_a_standing_fault() -> None:
    fault = PlaybackFault.process_level(
        "the manifest is torn", PlaybackFaultKind.ALBUM_UNREADABLE
    )
    status = ProgramStatus.radio(ProgramName("x"), NowPlaying(2, 12), fault)
    assert _headline(status) == "x [music] — playing 2 of 12: the manifest is torn"


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize(
    "kind",
    [
        PlaybackFaultKind.PLAYER_UNAVAILABLE,
        PlaybackFaultKind.PLAYER_CRASH,
        PlaybackFaultKind.PLAYER_FAILED,
    ],
)
def test_summary_never_says_playing_without_a_player(
    kind: PlaybackFaultKind, *, paused: bool
) -> None:
    fault = PlaybackFault.process_level("mpv is gone", kind)
    status = ProgramStatus.radio(ProgramName("x"), NowPlaying(2, 12), fault)
    assert _headline(replace(status, paused=paused)) == (
        "x [music] — stopped: mpv is gone"
    )


def _at(elapsed_ms: int, *, advancing: bool = False) -> PlaybackPosition:
    return PlaybackPosition(elapsed_ms, 195_000, advancing, 0.0)


def test_summary_says_how_far_into_the_track_playback_is() -> None:
    status = replace(_playing(), position=_at(72_000))
    assert _headline(status).endswith("playing 1 of 12, 1:12 of 3:15")
    paused = replace(status, paused=True)
    assert _headline(paused).endswith("paused 1 of 12, 1:12 of 3:15")


def test_summary_times_a_track_off_the_album_too() -> None:
    status = ProgramStatus.radio(ProgramName("saved"), None)
    unlisted = replace(status, unlisted=True, position=_at(72_000))
    assert _headline(unlisted).endswith("no longer in the album, 1:12 of 3:15")


def test_the_position_crosses_the_wire() -> None:
    record = replace(_playing(), position=_at(72_000)).to_dict()
    assert record["position"] == {
        "elapsed_ms": 72_000,
        "duration_ms": 195_000,
        "advancing": False,
        "speed": 1.0,
    }
    arrived = ProgramStatus.from_wire(JsonObject(record, "program"))
    assert _headline(arrived).endswith("playing 1 of 12, 1:12 of 3:15")


def test_nothing_playing_has_no_position() -> None:
    assert "position" not in ProgramStatus.idle().to_dict()
    assert "position" not in _playing().to_dict()  # nor a player that is down


def test_the_settings_and_the_next_track_cross_the_wire() -> None:
    settings = PlaybackSettings(shuffle=True, repeat=True, speed=1.25)
    original = replace(_playing(), settings=settings, has_next=True)

    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))

    assert (restored.settings, restored.has_next) == (settings, True)


@pytest.mark.parametrize("status", [ProgramStatus.idle(), _playing()])
def test_summary_shows_the_settings_under_the_headline(status: ProgramStatus) -> None:
    settings = PlaybackSettings(repeat=True, speed=1.25)
    noted = replace(status, settings=settings, creation=("making calm-1",))

    assert noted.summary().splitlines()[1:] == [
        "  Shuffle: Off · Repeat: On · Speed: 1.25x",
        "  making calm-1",
    ]


@pytest.mark.parametrize("status", [ProgramStatus.idle(), _playing()])
def test_a_warning_about_the_settings_is_shown_and_crosses_the_wire(
    status: ProgramStatus,
) -> None:
    assert "settings_warning" not in status.to_dict()
    warned = replace(status, settings_warning="Not saved.", creation=("making calm-1",))

    assert warned.summary().splitlines()[2:] == ["  Not saved.", "  making calm-1"]
    record = JsonObject.coerce(warned.to_dict(), "status")
    assert ProgramStatus.from_wire(record).settings_warning == "Not saved."


@pytest.mark.parametrize("kind", [None, *PlaybackFaultKind])
def test_a_skip_is_possible_unless_the_track_cannot_be_heard(
    kind: PlaybackFaultKind | None,  # None: all is well
) -> None:
    fault = None if kind is None else PlaybackFault(1, "a reason", kind)
    status = replace(_playing(), playback_error=fault)
    can_skip = kind in {None, PlaybackFaultKind.ALBUM_UNREADABLE}
    assert (status.can_skip, status.to_dict()["can_skip"]) == (can_skip, can_skip)


def test_no_skip_is_possible_when_nothing_plays() -> None:
    assert not ProgramStatus.idle().can_skip

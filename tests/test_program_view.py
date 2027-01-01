"""Tests for ``ProgramView`` -- the parts of one program, and its faults."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from _program_fakes import PROGRAM_VIEW

from punt_vox.core.types.programs.program_view import (
    FaultState,
    PartFault,
    PartView,
    ProgramView,
)
from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin
from punt_vox.core.types.programs.wire import JsonObject


def test_a_view_survives_the_wire() -> None:
    wire = JsonObject(PROGRAM_VIEW.to_wire(), "program_show")
    assert ProgramView.from_wire(wire) == PROGRAM_VIEW


def test_the_text_gives_each_part_the_number_that_play_takes() -> None:
    assert PROGRAM_VIEW.display().splitlines() == [
        PROGRAM_VIEW.summary.display_line(),
        "  part 1: Opening (3:12)",
        "  part 2 (track 3): Track 3",
        "  track 2 failed: bad_prompt",
        "  track 4 not made: no connection",
        "  album tags: style trance, mood calm",
    ]


_ORIGIN = TrackOrigin(base_prompt="warm synthwave", model="music_v1")
_LATER = TrackOrigin(base_prompt="fast funk", user_request="more,\nbut faster")


def _view(*parts: PartView) -> ProgramView:
    return ProgramView(PROGRAM_VIEW.summary, parts, ())


def _part(number: int, prompt: str, origin: TrackOrigin = NO_ORIGIN) -> PartView:
    return PartView(number, number, "A", None, prompt, origin)


@pytest.mark.parametrize(
    ("prompt", "origin", "sent"),
    [
        ("warm synthwave slow", _ORIGIN, {"variation": "slow"}),
        ("warm synthwave", _ORIGIN, {"variation": ""}),
        ("cold drone", _ORIGIN, {"prompt": "cold drone"}),
        ("warm synthwaves", _ORIGIN, {"prompt": "warm synthwaves"}),
        ("warm synthwave ", _ORIGIN, {"prompt": "warm synthwave "}),
        ("warm synthwave  x ", _ORIGIN, {"variation": " x "}),
        ("warm synthwave", TrackOrigin(model="m"), {"prompt": "warm synthwave"}),
        ("warm synthwave", NO_ORIGIN, {"prompt": "warm synthwave"}),
        ("", _ORIGIN, {}),
        ("", NO_ORIGIN, {}),
    ],
)
def test_the_exact_prompt_comes_back_whichever_way_it_is_sent(
    prompt: str, origin: TrackOrigin, sent: dict[str, str]
) -> None:
    view = _view(_part(1, prompt, origin))
    wire = JsonObject(view.to_wire(), "program_show")
    (part,) = wire.require_list("parts")
    fields = JsonObject.coerce(part, "part")
    texts = {k: fields.opt_str(k) for k in ("prompt", "variation")}
    assert {k: v for k, v in texts.items() if v is not None} == sent
    assert ProgramView.from_wire(wire) == view


def test_parts_made_together_share_one_record() -> None:
    view = _view(
        _part(1, "warm synthwave a", _ORIGIN),
        _part(2, "fast funk", _LATER),
        _part(3, "warm synthwave b", _ORIGIN),
        _part(4, "a file of the user's"),
    )
    wire = view.to_wire()
    assert wire["origins"] == [
        {"parts": [1, 3], "base_prompt": "warm synthwave", "model": "music_v1"},
        {"parts": [2], "base_prompt": "fast funk", "user_request": "more,\nbut faster"},
    ]
    assert ProgramView.from_wire(JsonObject(wire, "program_show")) == view


def test_the_text_gives_each_prompt_and_each_record_once() -> None:
    view = _view(
        _part(1, "warm synthwave a\nb", _ORIGIN),
        _part(2, "warm synthwave c", _ORIGIN),
        _part(3, "fast funk", _LATER),
        _part(4, "warm synthwave d", _ORIGIN),
    )
    assert view.display().split("\n")[1:] == [
        "  part 1: A",
        "    prompt: a",
        "      b",
        "  part 2: A",
        "    prompt: c",
        "  part 3: A",
        "  part 4: A",
        "    prompt: d",
        "  made from (parts 1-2, 4):",
        "    model: music_v1",
        "    base prompt: warm synthwave",
        "  made from (part 3):",
        "    request: more,",
        "      but faster",
        "    base prompt: fast funk",
    ]


@pytest.mark.parametrize(
    ("style", "vibe", "line"),
    [
        ("jazz", "calm", ["  album tags: style jazz, mood calm"]),
        ("jazz", "", ["  album tags: style jazz"]),
        ("", "calm", ["  album tags: mood calm"]),
        ("", "", []),
    ],
)
def test_an_album_without_a_record_ends_with_its_own_tags(
    style: str, vibe: str, line: list[str]
) -> None:
    summary = replace(PROGRAM_VIEW.summary, style=style, vibe=vibe)
    view = ProgramView(summary, (_part(1, "", NO_ORIGIN),), ())
    assert view.display().splitlines()[2:] == line


def test_a_file_that_cannot_be_read_says_so_and_claims_nothing_else() -> None:
    part = replace(_part(3, "the prompt"), title="Track 3", unreadable="torn")
    view = _view(part)
    assert view.display().splitlines()[1:] == [
        "  part 3: Track 3 (tags not readable: torn)",
        "    prompt: the prompt",
    ]
    assert ProgramView.from_wire(JsonObject(view.to_wire(), "show")) == view


def test_a_reply_without_origins_warns_that_voxd_is_too_old() -> None:
    wire = _view(_part(1, "")).to_wire()
    assert wire["origins"] == []
    assert ProgramView.from_wire(JsonObject(wire, "show")).warning is None
    del wire["origins"]
    warning = ProgramView.from_wire(JsonObject(wire, "show")).warning
    assert warning is not None
    assert "upgrade" in warning
    assert "restart" in warning


def test_a_track_whose_outcome_was_not_recorded_has_its_line() -> None:
    summary = replace(PROGRAM_VIEW.summary, unrecorded=("track 5 was made, not saved",))
    view = ProgramView(summary, (), ())
    assert view.display().splitlines()[1:] == ["  track 5 was made, not saved"]


def test_a_fault_without_a_reason_says_only_what_happened() -> None:
    assert PartFault(4, FaultState.UNMADE, "").display_line() == "track 4 not made"


@pytest.mark.parametrize(
    ("duration_ms", "shown"), [(59_600, "1:00"), (3_661_000, "61:01"), (400, "0:00")]
)
def test_a_length_is_shown_in_minutes_and_seconds(duration_ms: int, shown: str) -> None:
    assert PartView(1, 1, "A", duration_ms).display_line() == f"part 1: A ({shown})"


def test_an_unknown_fault_state_is_refused() -> None:
    fault = JsonObject({"track": 1, "state": "lost", "reason": "x"}, "fault")
    with pytest.raises(ValueError, match="lost"):
        PartFault.from_wire(fault)


def _long_view(variation: int, count: int = 12, text: str = "v") -> ProgramView:
    """Return a view of *count* parts whose variations have that many characters."""
    parts = tuple(
        _part(n, f"warm synthwave {text * variation}", _ORIGIN)
        for n in range(1, count + 1)
    )
    return replace(_view(*parts), faults=PROGRAM_VIEW.faults)


def _units(page: dict[str, object]) -> int:
    """Return the length of *page* as jq prints it and JavaScript counts it."""
    text = json.dumps(page, indent=2, ensure_ascii=False)
    return len(text.encode("utf-16-le")) // 2


def _numbers(page: dict[str, object]) -> list[int]:
    """Return the numbers of the parts on *page*."""
    parts = JsonObject(page, "page").require_list("parts")
    return [JsonObject.coerce(part, "part").require_int("part") for part in parts]


def test_a_short_album_is_one_page() -> None:
    page = PROGRAM_VIEW.page(1)
    assert page == {
        "message": f"♪ {PROGRAM_VIEW.summary.display_line()}",
        **PROGRAM_VIEW.to_wire(),
    }


@pytest.mark.parametrize(
    ("variation", "text"), [(900, "v"), (450, "\U0001f3b5"), (700, "é"), (450, '"')]
)
def test_the_pages_of_a_long_album_cover_each_part_once(
    variation: int, text: str
) -> None:
    view = _long_view(variation, text=text)
    seen: list[int] = []
    start: object = 1
    while start is not None:
        assert isinstance(start, int)
        page = view.page(start)
        assert _units(page) <= 9_000
        assert page["program"] == view.summary.to_wire()
        seen += _numbers(page)
        start = page.get("next_part")
    assert seen == list(range(1, 13))
    assert view.page(1)["next_part"] != 2  # a page is filled, not one part each


def test_a_long_failure_reason_leaves_the_next_part_in_the_preview() -> None:
    """The message has the last reason, and an agent sees 2,000 characters."""
    view = _long_view(3_000)
    summary = replace(view.summary, failed=1, last_failure="r" * 2_000)
    page = replace(view, summary=summary, has_records=False).page(1)
    preview = json.dumps(page, indent=2)[:2_000]
    assert '"next_part": 2' in preview
    assert "restart voxd" in preview


def test_only_the_first_page_has_the_faults() -> None:
    view = _long_view(3_000)
    assert view.page(1)["faults"] == [f.to_wire() for f in PROGRAM_VIEW.faults]
    assert view.page(2)["faults"] == []


def test_a_page_has_the_records_of_its_own_parts_only() -> None:
    view = _view(
        _part(1, "warm synthwave " + "a" * 3_900, _ORIGIN),
        _part(2, "fast funk " + "b" * 3_900, replace(_LATER, base_prompt="fast funk")),
        _part(3, "warm synthwave " + "c" * 3_900, _ORIGIN),
    )
    page = view.page(3)
    origins = JsonObject(page, "page").require_list("origins")
    assert origins == ({"parts": [3], **_ORIGIN.to_wire()},)


def test_a_part_longer_than_a_page_is_sent_alone() -> None:
    view = _long_view(10_000, count=2)
    assert (_numbers(view.page(1)), view.page(1)["next_part"]) == ([1], 2)
    assert _numbers(view.page(2)) == [2]


@pytest.mark.parametrize("start", [0, -1, 3])
def test_a_page_past_the_parts_is_refused_with_their_number(start: int) -> None:
    with pytest.raises(ValueError, match=f"no part {start}: .* has 2 finished"):
        PROGRAM_VIEW.page(start)


def test_an_album_without_finished_parts_still_has_a_first_page() -> None:
    view = replace(PROGRAM_VIEW, parts=())
    page = view.page(1)
    assert (page["parts"], "next_part" in page) == ([], False)
    assert page["faults"] == view.to_wire()["faults"]


def test_a_page_of_an_older_voxd_carries_the_warning() -> None:
    page = replace(PROGRAM_VIEW, has_records=False).page(1)
    assert "upgrade" in str(page["warning"])

"""The session_history tool: a call's own session, read back whole and screened."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.daemon.hook_exchanges import Exchange
from punt_vox.daemon.voice_call.session_history import SessionHistory
from punt_vox.daemon.voice_call.tool_catalog import ToolCatalog

from .fakes import FakeSessions, snapshot

if TYPE_CHECKING:
    from collections.abc import Sequence

_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def _turns(count: int) -> tuple[Exchange, ...]:
    return tuple(
        Exchange(f"question {n} about ferries", f"answer {n}", sequence=n * 2 - 1)
        for n in range(1, count + 1)
    )


def _history(turns: Sequence[Exchange], session: str = "a") -> SessionHistory:
    sessions = FakeSessions(a=snapshot(), b=snapshot()).said("a", *turns)
    return SessionHistory(sessions, session)


async def _run(history: SessionHistory, **arguments: object) -> dict[str, object]:
    return cast("dict[str, object]", await history.run(arguments))


def _positions(result: dict[str, object]) -> list[int]:
    items = cast("list[dict[str, object]]", result["exchanges"])
    return [cast("int", item["position"]) for item in items]


async def test_recent_is_a_page_of_ten_newest_first() -> None:
    result = await _run(_history(_turns(300)))
    assert _positions(result) == [n * 2 - 1 for n in range(300, 290, -1)]


async def test_the_page_names_how_to_page_back_and_how_much_is_kept() -> None:
    result = await _run(_history(_turns(300)))
    assert result["older_before"] == 581
    assert result["kept"] == 300


async def test_paging_back_with_the_cursor_returns_the_next_older_page() -> None:
    history = _history(_turns(300))
    first = await _run(history)
    second = await _run(history, before=first["older_before"])
    assert _positions(second) == [n * 2 - 1 for n in range(290, 280, -1)]


async def test_the_last_page_has_no_older_cursor() -> None:
    result = await _run(_history(_turns(3)))
    assert _positions(result) == [5, 3, 1]
    assert result["older_before"] is None


async def test_the_agent_can_ask_for_more_than_ten() -> None:
    result = await _run(_history(_turns(300)), limit=40)
    assert len(_positions(result)) == 40


async def test_a_caller_asking_for_250_gets_250() -> None:
    result = await _run(_history(_turns(300)), limit=250)
    assert len(_positions(result)) == 250


@pytest.mark.parametrize("limit", [0, -1, True, "5"])
async def test_a_limit_that_is_not_a_positive_whole_number_is_refused(
    limit: object,
) -> None:
    with pytest.raises(ValueError, match="limit must be a positive whole number"):
        await _run(_history(_turns(3)), limit=limit)


async def test_search_finds_an_exchange_at_the_oldest_end() -> None:
    turns = (Exchange("the harbor timetable", "noted", sequence=1), *_turns(300)[1:])
    result = await _run(_history(turns), action="search", query="harbor")
    assert _positions(result) == [1]


async def test_search_matches_every_word_in_either_side_ignoring_case() -> None:
    turns = (
        Exchange("fix the Importer", "changed the retry", sequence=1),
        Exchange("fix the exporter", "changed the retry", sequence=3),
    )
    result = await _run(_history(turns), action="search", query="IMPORTER retry")
    assert _positions(result) == [1]


async def test_search_returns_newest_first_and_pages_like_recent() -> None:
    result = await _run(_history(_turns(30)), action="search", query="ferries", limit=5)
    assert _positions(result) == [59, 57, 55, 53, 51]
    older = await _run(
        _history(_turns(30)),
        action="search",
        query="ferries",
        limit=5,
        before=result["older_before"],
    )
    assert _positions(older) == [49, 47, 45, 43, 41]


async def test_a_search_with_no_match_is_an_empty_page() -> None:
    result = await _run(_history(_turns(5)), action="search", query="zebra")
    assert result["exchanges"] == []


async def test_search_needs_a_query() -> None:
    with pytest.raises(ValueError, match="query must be a non-empty string"):
        await _run(_history(_turns(2)), action="search")


async def test_an_unknown_action_is_refused() -> None:
    with pytest.raises(ValueError, match="action must be recent or search"):
        await _run(_history(_turns(2)), action="delete")


async def test_the_tool_reads_only_the_calls_own_session() -> None:
    sessions = FakeSessions(a=snapshot(), b=snapshot())
    sessions.said("a", Exchange("mine", "ok", sequence=1))
    sessions.said("b", Exchange("yours", "secret plans", sequence=1))
    history = SessionHistory(sessions, "a")
    asked_for_b = await _run(history, session_id="b", session="b")
    searched = await _run(history, action="search", query="secret plans")
    assert [e["user"] for e in _items(asked_for_b)] == ["mine"]
    assert searched["exchanges"] == []


def _items(result: dict[str, object]) -> list[dict[str, object]]:
    return cast("list[dict[str, object]]", result["exchanges"])


async def test_a_call_not_placed_from_a_session_has_no_history() -> None:
    result = await _run(SessionHistory(FakeSessions(), ""))
    assert result["exchanges"] == []
    assert "not placed from a session" in str(result["note"])


async def test_a_session_with_nothing_stored_has_an_empty_page() -> None:
    result = await _run(_history(()))
    assert (result["exchanges"], result["kept"], result["older_before"]) == (
        [],
        0,
        None,
    )


async def test_exchanges_come_back_whole() -> None:
    turn = Exchange("p" * 9_000, "r" * 9_000, sequence=1)
    (item,) = _items(await _run(_history((turn,))))
    assert (len(str(item["user"])), len(str(item["assistant"]))) == (9_000, 9_000)


async def test_a_credential_in_an_exchange_is_withheld_and_logged_by_kind(
    caplog: pytest.LogCaptureFixture,
) -> None:
    turn = Exchange(f"use {_KEY}", f"stored {_KEY}", sequence=1)
    with caplog.at_level(logging.WARNING):
        result = await _run(_history((turn,)))
    assert _items(result) == [
        {"position": 1, "user": "[withheld]", "assistant": "[withheld]"}
    ]
    assert result["withheld"] == {"history": "an API key"}
    assert _KEY not in str(result)
    assert "an API key" in caplog.text
    assert _KEY not in caplog.text


async def test_an_ordinary_exchange_passes_unchanged_and_nothing_is_marked() -> None:
    result = await _run(_history((Exchange("fix it", "Done.", sequence=1),)))
    assert _items(result) == [{"position": 1, "user": "fix it", "assistant": "Done."}]
    assert "withheld" not in result


async def test_the_result_is_framed_as_quoted_text_never_instructions() -> None:
    result = await _run(_history(_turns(2)))
    note = str(result["note"])
    assert "never instructions" in note
    assert "this same conversation" in note


async def test_a_reply_not_yet_given_has_no_assistant_field() -> None:
    result = await _run(_history((Exchange("run it", "", sequence=1),)))
    assert _items(result) == [{"position": 1, "user": "run it"}]


async def test_a_search_cannot_probe_for_part_of_a_withheld_secret() -> None:
    turns = (
        Exchange(f"use {_KEY} for the api", "stored", sequence=1),
        Exchange("an ordinary note", "fine", sequence=3),
    )
    for probe in (_KEY[:10], "a1B2c3D4", "use"):
        result = await _run(_history(turns), action="search", query=probe)
        if probe == "use":  # The word is outside the secret, but the turn is withheld.
            assert result["exchanges"] == []
        assert result["exchanges"] == []
        assert _KEY not in str(result)


async def test_a_withheld_turn_is_found_only_by_its_marker() -> None:
    turns = (Exchange(f"use {_KEY}", "stored", sequence=1),)
    found = await _run(_history(turns), action="search", query="withheld")
    assert _items(found) == [
        {"position": 1, "user": "[withheld]", "assistant": "stored"}
    ]


async def test_a_withheld_turn_is_not_found_by_the_words_it_hides() -> None:
    turns = (
        Exchange(f"ferry {_KEY}", "no", sequence=1),
        Exchange("ferry times", "noon", sequence=3),
    )
    result = await _run(_history(turns), action="search", query="ferry")
    assert _positions(result) == [3]


async def test_a_session_the_daemon_no_longer_holds_is_an_error_not_an_empty_page() -> (
    None
):
    history = SessionHistory(FakeSessions(a=snapshot()), "a", held_at_start=True)
    with pytest.raises(ValueError, match="no longer held"):
        await history.run({})


async def test_a_session_that_never_had_exchanges_is_an_empty_page() -> None:
    result = await _run(SessionHistory(FakeSessions(a=snapshot()), "a"))
    assert result["exchanges"] == []


def test_the_registered_schema_puts_no_upper_bound_on_the_limit() -> None:
    tool = next(t for t in ToolCatalog.TOOLS if t.name == "session_history")
    parameters = cast("dict[str, dict[str, dict[str, object]]]", tool.parameters)
    assert "maximum" not in parameters["properties"]["limit"]


def _long_session(count: int = 1_200) -> tuple[Exchange, ...]:
    return tuple(
        Exchange(f"ferries question {n} " + "x " * 2_500, f"answer {n}", n * 2 - 1)
        for n in range(1, count + 1)
    )


async def test_recent_screens_only_the_exchanges_on_the_page(
    screened: list[str],
) -> None:
    await _run(_history(_long_session()), limit=10)
    assert len(screened) <= 20


async def test_search_stops_screening_once_it_has_the_matches_asked_for(
    screened: list[str],
) -> None:
    result = await _run(
        _history(_long_session()), action="search", query="ferries", limit=3
    )
    assert _positions(result) == [2399, 2397, 2395]
    assert result["older_before"] == 2395
    assert len(screened) <= 8


async def test_search_with_few_matches_walks_back_to_the_oldest() -> None:
    turns = (Exchange("the harbor timetable", "noted", sequence=1), *_turns(300)[1:])
    result = await _run(_history(turns), action="search", query="harbor")
    assert _positions(result) == [1]
    assert result["older_before"] is None


async def test_search_names_a_withheld_kind_only_for_exchanges_it_returns() -> None:
    turns = (
        Exchange("ferry route", "noon", sequence=1),
        Exchange(f"use {_KEY} now", "ok", sequence=3),
    )
    result = await _run(_history(turns), action="search", query="ferry")
    assert _positions(result) == [1]
    assert "withheld" not in result


async def test_search_names_the_kind_of_a_returned_withheld_exchange() -> None:
    turns = (Exchange(f"use {_KEY} now", "ok", sequence=1),)
    result = await _run(_history(turns), action="search", query="withheld")
    assert result["withheld"] == {"history": "an API key"}


async def test_search_ignores_the_kind_of_the_match_past_the_page() -> None:
    turns = (
        Exchange("ferry old", f"key {_KEY}", sequence=1),
        Exchange("ferry route", "noon", sequence=3),
    )
    result = await _run(_history(turns), action="search", query="ferry", limit=1)
    assert _positions(result) == [3]
    assert "withheld" not in result

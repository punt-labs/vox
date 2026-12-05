"""Tests for the mode of a call and the reason it is fresh."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.voxd.hook_exchanges import Exchange
from punt_vox.voxd.voice_call.call_context import CallContext

from .fakes import FakeSessions, snapshot

if TYPE_CHECKING:
    from punt_vox.voxd.hook_snapshot import HookContextSnapshot

_FAILURE = {"relay_seq": 1, "tool": "Bash", "result": "boom"}
_DECISION = {"notification_type": "idle_prompt", "message": "Which?", "seq": 1}


def _context(msg: dict[str, object], **sessions: HookContextSnapshot) -> CallContext:
    return CallContext.for_request(msg, FakeSessions(**sessions))


class TestMode:
    def test_a_request_naming_no_session_is_fresh_for_that_reason(self) -> None:
        context = _context({})
        assert (context.mode, context.block) == ("fresh:no-session-id", None)

    def test_a_session_voxd_holds_no_context_for_is_fresh_for_that_reason(
        self,
    ) -> None:
        assert _context({"session_id": "gone"}).mode == "fresh:no-context"

    def test_a_snapshot_holding_nothing_to_continue_is_fresh_for_that_reason(
        self,
    ) -> None:
        context = _context({"session_id": "a"}, a=snapshot(goal=None))
        assert (context.mode, context.block) == ("fresh:no-goal", None)

    def test_a_snapshot_with_a_goal_is_a_session_call(self) -> None:
        context = _context({"session_id": "a"}, a=snapshot())
        assert context.mode == "session"
        assert context.block is not None

    @pytest.mark.parametrize(
        "fields", [{"open_failure": _FAILURE}, {"pending_decision": _DECISION}]
    )
    def test_a_goalless_snapshot_still_continues_what_is_open(
        self, fields: dict[str, object]
    ) -> None:
        context = _context({"session_id": "a"}, a=snapshot(goal=None, **fields))
        assert context.mode == "session"
        assert context.block is not None

    def test_a_goalless_snapshot_with_only_a_running_tool_is_fresh(self) -> None:
        context = _context(
            {"session_id": "a"}, a=snapshot(goal=None, in_flight_tool="Edit")
        )
        assert context.mode == "fresh:no-goal"


class TestShortId:
    def test_it_is_the_first_eight_characters(self) -> None:
        context = _context(
            {"session_id": "0123456789abc"}, **{"0123456789abc": snapshot()}
        )
        assert context.short_id == "01234567"

    def test_it_is_a_dash_when_no_session_was_named(self) -> None:
        assert _context({}).short_id == "-"


class TestLogging:
    def test_the_success_case_is_logged_with_what_it_holds(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            _context({"session_id": "abcdefghij"}, abcdefghij=snapshot())
        assert "Call context: session abcdefgh, goal yes, decision no, failure no" in (
            caplog.text
        )

    def test_a_goalless_snapshot_logs_what_else_it_holds(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            _context(
                {"session_id": "abcdefghij"},
                abcdefghij=snapshot(goal=None, open_failure=_FAILURE),
            )
        assert "goal no, decision no, failure yes" in caplog.text

    def test_an_empty_snapshot_is_logged_as_fresh(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            _context({"session_id": "abcdefghij"}, abcdefghij=snapshot(goal=None))
        assert "Call opens fresh: session abcdefgh holds nothing" in caplog.text

    def test_an_unknown_session_is_logged_as_fresh(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            _context({"session_id": "abcdefghij"})
        assert "Call opens fresh: no hook context" in caplog.text


class TestLookup:
    @pytest.mark.parametrize("value", [7, ["abc"], None, "", "  ", "x" * 257])
    def test_a_session_id_that_is_not_valid_is_refused(self, value: object) -> None:
        with pytest.raises(ValueError, match="call_start requires a valid session_id"):
            _context({"session_id": value})

    def test_a_failure_that_is_not_an_unknown_session_is_not_swallowed(self) -> None:
        class Broken:
            def snapshot(self, session: str) -> HookContextSnapshot:
                raise ValueError("the store is broken")

            def exchanges(self, session: str) -> tuple[Exchange, ...]:
                return ()

            def earlier_lost(self, session: str) -> str:
                return ""

        with pytest.raises(ValueError, match="the store is broken"):
            CallContext.for_request({"session_id": "abc"}, Broken())

    def test_the_longest_valid_session_id_is_accepted(self) -> None:
        key = "x" * 256
        assert _context({"session_id": key}, **{key: snapshot()}).mode == "session"


class TestExchanges:
    def test_the_sessions_exchanges_reach_its_block(self) -> None:
        sessions = FakeSessions(a=snapshot()).said("a", Exchange("fix it", "Done."))
        context = CallContext.for_request({"session_id": "a"}, sessions)
        assert context.block is not None
        assert "Done." in context.block.render()

    def test_a_session_with_no_exchanges_has_a_block_without_them(self) -> None:
        context = _context({"session_id": "a"}, a=snapshot())
        assert context.block is not None
        assert "recent_exchanges" not in context.block.render().splitlines()[-1]


class TestExchangesAlone:
    def test_a_goalless_session_with_exchanges_is_a_session_call(self) -> None:
        sessions = FakeSessions(a=snapshot(goal=None)).said("a", Exchange("q", "r"))
        context = CallContext.for_request({"session_id": "a"}, sessions)
        assert context.mode == "session"

    def test_the_log_names_the_exchange_count(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sessions = FakeSessions(a=snapshot()).said(
            "a", Exchange("q", "r"), Exchange("q2", "r2")
        )
        with caplog.at_level(logging.INFO):
            CallContext.for_request({"session_id": "abcdefghij"}, sessions)
            CallContext.for_request({"session_id": "a"}, sessions)
        assert "exchanges 2" in caplog.text

    def test_a_goal_that_is_all_paste_is_logged_as_no_goal(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        paste = "<pasted_content id=1>jfreeman@keble vox % make</pasted_content>"
        sessions = FakeSessions(a=snapshot(goal=paste))
        with caplog.at_level(logging.INFO):
            context = CallContext.for_request({"session_id": "a"}, sessions)
        assert context.mode == "fresh:no-goal"
        assert "goal no" in caplog.text
        assert "goal yes" not in caplog.text


class TestHistory:
    async def test_a_session_call_reads_its_own_sessions_exchanges(self) -> None:
        sessions = FakeSessions(a=snapshot()).said("a", Exchange("hi", "hello", 1))
        context = CallContext.for_request({"session_id": "a"}, sessions)
        result = cast("dict[str, object]", await context.history.run({}))
        assert result["exchanges"] == [
            {"position": 1, "user": "hi", "assistant": "hello"}
        ]

    @pytest.mark.parametrize("msg", [{}, {"session_id": "gone"}])
    async def test_a_fresh_call_has_no_history(self, msg: dict[str, object]) -> None:
        result = cast("dict[str, object]", await _context(msg).history.run({}))
        assert result["exchanges"] == []

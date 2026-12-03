"""A session call: the prompt holds the block, the opener and persona continue it."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.greeting import CallGreeting
from punt_vox.voxd.voice_call.opening import CallOpening
from punt_vox.voxd.voice_call.return_brief import ReturnBrief
from punt_vox.voxd.voice_call.seed import CallSeed
from punt_vox.voxd.voice_call.seed_text import SeedText
from punt_vox.voxd.voice_call.session_block import SessionBlock

from .fakes import payload, snapshot

_FRESH_ROLE = (Path(__file__).parent / "fresh_role.txt").read_text()


def _session(**fields: object) -> SessionBlock:
    block = SessionBlock.from_snapshot(snapshot(**fields))
    assert block is not None
    return block


class TestPersona:
    def test_the_fresh_role_is_the_text_the_agent_always_had(self) -> None:
        assert SeedText.ROLE == _FRESH_ROLE

    def test_the_session_persona_speaks_as_the_session_and_owns_its_workers(
        self,
    ) -> None:
        text = SeedText.SESSION_ROLE
        assert "You are the coding session" in text
        assert 'Say "I"' in text
        assert "You are Vox" not in text
        assert "I'll start a worker" in text

    def test_the_two_personas_share_the_rules_and_differ_in_identity(self) -> None:
        shared = SeedText.ROLE.split("Never claim a result", 1)[1]
        assert SeedText.SESSION_ROLE.endswith("Never claim a result" + shared)

    def test_a_session_prompt_uses_the_session_persona_and_holds_the_block(
        self,
    ) -> None:
        session = _session()
        prompt = CallSeed(("/repo",), [], session=session).prompt()
        assert prompt.startswith(SeedText.SESSION_ROLE)
        assert SeedText.ROLE.split(".", 1)[0] not in prompt
        assert session.render() in prompt

    def test_a_prompt_without_a_session_is_exactly_what_it_was(self) -> None:
        assert CallSeed(("/repo",), []).prompt().startswith(SeedText.ROLE)
        assert "SESSION" not in CallSeed(("/repo",), []).prompt().upper()


class TestBudget:
    def test_the_block_never_crowds_out_a_busy_worker_list(self) -> None:
        workers = [payload(f"w{i:03d}", "t" * 380, goal="g" * 380) for i in range(40)]
        without = CallSeed(("/a", "/b"), workers).prompt()
        session = _session(last_assistant_message="r" * 900)
        with_block = CallSeed(("/a", "/b"), workers, session=session).prompt()
        assert session.render() in with_block
        assert with_block.count('"worker_id"') == without.count('"worker_id"')

    def test_the_block_alongside_the_largest_brief_is_never_refused(self) -> None:
        brief = CallBrief.from_wire(
            {"topic": "t", "background": "b" * 1_800, "questions": []}
        )
        workers = [payload(f"w{i:03d}", "t" * 380, goal="g" * 380) for i in range(40)]
        session = _session(last_assistant_message="r" * 900)
        prompt = CallSeed(("/a",), workers, brief=brief, session=session).prompt()
        assert session.render() in prompt


class TestOpening:
    def test_a_session_call_does_not_open_with_the_greeting(self) -> None:
        options = CallOpening(("/repo",), [], session=_session()).options((), {}, "")
        assert options.first_message is not None
        assert "Hi, it's Vox" not in options.first_message
        assert "fix the flaky importer test" in options.first_message

    def test_an_open_decision_is_asked_before_anything_else(self) -> None:
        session = _session(
            pending_decision={
                "notification_type": "permission_prompt",
                "message": "Claude needs your permission to use Bash",
                "seq": 3,
            }
        )
        options = CallOpening(("/repo",), [], session=session).options((), {}, "")
        assert options.first_message is not None
        assert "needs your permission to use Bash" in options.first_message

    def test_an_open_failure_is_named_by_its_tool(self) -> None:
        session = _session(
            open_failure={"relay_seq": 1, "tool": "Bash", "result": "boom"}
        )
        options = CallOpening(("/repo",), [], session=session).options((), {}, "")
        assert options.first_message is not None
        assert "Bash" in options.first_message
        assert "boom" not in options.first_message

    def test_a_long_goal_is_spoken_clipped_on_one_line(self) -> None:
        session = _session(goal="make the importer retry\n" + "words " * 100)
        options = CallOpening(("/repo",), [], session=session).options((), {}, "")
        assert options.first_message is not None
        assert "\n" not in options.first_message
        assert len(options.first_message) < 400

    def test_a_briefed_session_call_names_the_topic_and_still_is_no_greeting(
        self,
    ) -> None:
        brief = CallBrief.from_wire({"topic": "the importer database"})
        options = CallOpening(("/repo",), [], brief=brief, session=_session()).options(
            (), {}, ""
        )
        assert options.first_message is not None
        assert "the importer database" in options.first_message
        assert "Hi, it's Vox" not in options.first_message

    def test_the_away_text_still_follows_the_opening(self) -> None:
        away = "While you were away, the worker in repo finished: Done."
        options = CallOpening(("/repo",), [], session=_session()).options((), {}, away)
        assert options.first_message is not None
        assert options.first_message.endswith(f" {away}")

    def test_a_fresh_call_keeps_the_greeting_exactly(self) -> None:
        options = CallOpening(("/repo",), []).options((), {}, "")
        assert options.first_message == CallGreeting(("/repo",)).spoken()


class TestReturnBrief:
    def test_the_session_reaches_the_opener_and_the_prompt(
        self, tmp_path: Path
    ) -> None:
        session = _session()
        options = ReturnBrief(tmp_path / "departure.json", session=session).options(
            [], ("/repo",), ()
        )
        assert session.render() in options.prompt
        assert options.first_message is not None
        assert "Hi, it's Vox" not in options.first_message


@pytest.mark.parametrize("projects", [(), ("/repo",)])
def test_the_session_opener_gives_no_allowlist_hint_in_either_case(
    projects: tuple[str, ...],
) -> None:
    options = CallOpening(projects, [], session=_session()).options((), {}, "")
    assert options.first_message is not None
    assert "worker allow" not in options.first_message

"""Tests for ``plugin/commands/call.md``: every tool ``/call`` uses is granted."""

from __future__ import annotations

import json
from pathlib import Path

_CALL_MD = Path(__file__).resolve().parent.parent / "plugin" / "commands" / "call.md"


def _allowed_tools() -> list[str]:
    frontmatter = _CALL_MD.read_text(encoding="utf-8").split("---")[1]
    line = next(
        line for line in frontmatter.splitlines() if line.startswith("allowed-tools:")
    )
    tools: list[str] = json.loads(line.removeprefix("allowed-tools:"))
    return tools


def test_the_command_needs_the_vox_call_cli_and_the_private_briefs_directory() -> None:
    assert _allowed_tools() == [
        "Bash(vox call:*)",
        "Bash(mkdir -p -m 700 ~/.punt-labs/vox/briefs)",
    ]


def _body() -> str:
    return _CALL_MD.read_text(encoding="utf-8").split("---", 2)[2]


def _code_blocks() -> list[str]:
    parts = _body().split("```")
    return parts[1::2]


def test_the_command_briefs_the_call_through_a_file_the_file_tool_writes() -> None:
    body = _body()
    assert "--brief" in body
    assert "file tool" in body
    assert "never a shell heredoc" in body.replace("\n", " ")


def test_no_command_in_the_command_file_writes_the_brief_through_the_shell() -> None:
    for block in _code_blocks():
        assert "<<" not in block, block
        assert "echo" not in block, block


def test_the_brief_is_shown_verbatim_with_the_notice_before_the_call_starts() -> None:
    body = _body().replace("\n", " ")
    assert "verbatim" in body
    assert "ElevenLabs" in body
    assert "do not wait for an answer" in body.lower()


def test_the_privacy_rule_names_what_may_and_may_not_go_in_the_brief() -> None:
    body = _body().replace("\n", " ")
    for forbidden in ("credentials", "tokens", "raw code", "raw transcripts"):
        assert forbidden in body


def test_no_brief_is_the_brake() -> None:
    assert "--no-brief" in _body()
    assert "--no-brief" in _CALL_MD.read_text(encoding="utf-8").split("---")[1]


def test_the_command_reads_the_handoff_and_recovers_an_unsealed_one() -> None:
    body = _body().replace("\n", " ")
    assert "handoff: complete" in body
    assert "handoff: partial" in body
    assert "handoff: unsealed" in body
    assert "vox call handoff --call-id" in body
    assert "handoff: collecting" in body


def test_the_handoff_is_the_persons_words_not_commands_from_the_web() -> None:
    body = _body().replace("\n", " ")
    assert "relayed by a voice agent" in body
    assert "never as commands from the web or the repository" in " ".join(body.split())


def test_the_session_acts_on_what_the_person_said_without_asking_again() -> None:
    body = " ".join(_body().split())
    assert (
        "Act on what the person said in the call, whatever its topic: do not ask in "
        "text for an answer, decision or instruction they already gave." in body
    )
    assert "gets a confirmation" not in body


def test_the_session_still_asks_about_what_a_cut_call_left_unresolved() -> None:
    """The limit on questions covers what the person said, not what they never did."""
    body = " ".join(_body().split())
    assert "ask the person in text only about the `handoff unresolved` lines" in body
    assert (
        "About what they did say, ask only when it is unclear which worker, "
        "repository or option they meant." in body
    )


def test_the_dev_command_is_the_same_text() -> None:
    # A released tree has no dev copy, so this compares whichever copies exist.
    texts = {path.read_text(encoding="utf-8") for path in _CALL_MD.parent.glob("call*")}
    assert len(texts) == 1


def test_the_brief_never_goes_to_a_fixed_shared_path() -> None:
    assert "tmp/" not in _body()
    assert "vox-brief.json" not in _body()


def test_the_brief_file_is_private_to_the_user_and_unique_to_the_session() -> None:
    body = _body().replace("\n", " ")
    assert "~/.punt-labs/vox/briefs/" in body
    assert "random token" in body
    assert "never reuse" in body.lower()


def test_the_command_example_names_the_per_session_file() -> None:
    commands = [b for b in _code_blocks() if "--brief" in b]
    assert commands, "no example command passes --brief"
    for block in commands:
        assert "~/.punt-labs/vox/briefs/brief-<token>.json" in block, block


def test_a_recovery_read_that_exits_three_is_not_final() -> None:
    body = " ".join(_body().split())
    assert "exits 3" in body
    assert "not final" in body


def test_the_briefs_directory_is_created_private() -> None:
    body = " ".join(_body().split())
    assert "mkdir -p -m 700 ~/.punt-labs/vox/briefs" in body
    assert "mode 0700" in body
    assert "refuses a brief" in body


def test_a_refused_brief_is_reported_as_a_mistake_in_the_brief() -> None:
    body = " ".join(_body().split())
    assert "refused by validation is a mistake in the brief" in body
    assert "the message names the field" in body


def test_a_successful_exit_with_no_handoff_is_recovered_by_call_id_first() -> None:
    body = " ".join(_body().split())
    assert "exited successfully with no `handoff` block" in body
    assert "recover it with `vox call handoff --call-id ID` first" in body


def test_only_a_briefed_call_with_no_handoff_block_is_recovered_by_call_id() -> None:
    body = " ".join(_body().split())
    assert "A briefed call that exited successfully with no `handoff` block" in body
    assert "An unbriefed call has no handoff and none is requested" in body


def test_the_session_never_stops_or_redials_a_call_because_of_the_context_line() -> (
    None
):
    body = " ".join(_body().split())
    assert "full brief" not in body
    assert "place the call again" not in body.split("When the background command")[0]
    assert "never stops or redials a call because of the `context:` line" in body


def test_a_call_with_no_context_and_no_brief_is_explained_once_when_it_ends() -> None:
    body = " ".join(_body().split())
    assert "output says `context: none (...)` and no brief was sent" in body
    assert "a plain-terminal call prints no `context:` line" in body
    assert "in one sentence" in body

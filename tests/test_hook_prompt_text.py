"""A prompt's own words: the task the person gave, apart from what they pasted."""

from __future__ import annotations

import logging

import pytest

from punt_vox.core.hook_context_projection import HookText
from punt_vox.daemon.hook_prompt_text import PromptText

_TERMINAL = "\n".join(f"jfreeman@keble vox % step {n}\nout {n}" for n in range(8))


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        ("fix the importer", "fix the importer"),
        ("<pasted_content id=1>jfreeman@keble vox % make</pasted_content>", ""),
        (
            "why does this fail? <pasted_content id=1>x\ny</pasted_content> thanks",
            "why does this fail? thanks",
        ),
        ("look at this <pasted_content id=2>unclosed paste\nmore", "look at this"),
        ("see [Pasted text #1 +42 lines] please", "see please"),
        ("[Pasted text #1 +42 lines]", ""),
        (_TERMINAL, ""),
        ("why does this fail?\n\n" + _TERMINAL, "why does this fail?"),
        ("", ""),
    ],
)
def test_the_own_words_are_what_is_left_outside_the_paste(raw: str, words: str) -> None:
    assert PromptText(raw).words == words


def test_a_short_multi_line_prompt_is_the_persons_words() -> None:
    raw = "first\nsecond\nthird"
    assert PromptText(raw).words == raw


@pytest.mark.parametrize(
    "raw", ["<pasted_content id=1>x</pasted_content>", "a [Pasted text #2 +9 lines]"]
)
def test_a_prompt_with_a_paste_says_so(raw: str) -> None:
    assert PromptText(raw).has_paste


def test_a_prompt_without_a_paste_says_so() -> None:
    assert not PromptText("fix it").has_paste


def test_no_words_ever_hold_a_pasted_content_tag() -> None:
    raw = (
        "a <pasted_content id=1>b</pasted_content> c </pasted_content> <pasted_content"
    )
    assert "pasted_content" not in PromptText(raw).words


def test_a_slash_command_is_a_command_and_has_no_goal_words() -> None:
    assert PromptText("/vox:call").is_command
    assert not PromptText("/README.md is stale").is_command


@pytest.mark.parametrize("raw", [None, 7, ["a"]])
def test_a_prompt_that_is_not_text_has_no_words(raw: object) -> None:
    assert PromptText(raw).words == ""


_STEPS = "\n".join(f"{n}. do step {n} of the migration" for n in range(1, 16))
_LEAD = "Please migrate the importer.\nKeep the old API.\nNo new deps.\nTests first."


def test_a_typed_numbered_spec_with_no_blank_line_keeps_its_first_lines() -> None:
    spec = "\n".join(f"{n}. requirement {n}" for n in range(1, 15))
    prompt = PromptText(spec)
    assert prompt.words == "1. requirement 1\n2. requirement 2\n3. requirement 3"
    assert not prompt.has_paste


def test_a_four_line_lead_before_fifteen_typed_steps_is_not_lost() -> None:
    prompt = PromptText(f"{_LEAD}\n\n{_STEPS}")
    assert prompt.words.startswith("Please migrate the importer.")
    assert prompt.words.count("\n") == 2
    assert "step 5" not in prompt.words


def test_a_terminal_session_pasted_without_tags_is_still_no_goal() -> None:
    assert PromptText(_TERMINAL).words == ""
    assert PromptText(_TERMINAL).has_paste


def test_a_typed_lead_before_an_untagged_terminal_paste_is_the_goal() -> None:
    assert PromptText("fix this\n\n" + _TERMINAL).words == "fix this"


def test_the_heuristic_logs_line_counts_never_the_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        PromptText(_STEPS)
    (record,) = [r for r in caplog.records if r.name.endswith("hook_prompt_text")]
    assert "kept 3 of 15 lines" in record.getMessage()
    assert "migration" not in caplog.text


def test_a_tag_alone_removing_text_is_not_logged_as_the_heuristic(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        PromptText("why? <pasted_content id=1>x</pasted_content>")
    assert caplog.records == []


_THIRTEEN = "\n".join("abcdefghijklm")


@pytest.mark.parametrize(
    ("raw", "typed"),
    [
        ("fix the importer", "fix the importer"),
        (_THIRTEEN, _THIRTEEN),
        (_TERMINAL, _TERMINAL),
        ("a\n\n" + "\n".join("bcdefghijklmn"), "a\n\n" + "\n".join("bcdefghijklmn")),
        (
            "why? <pasted_content id=1>x\ny</pasted_content> thanks",
            "why? [pasted text omitted] thanks",
        ),
        ("see [Pasted text #1 +42 lines] please", "see [pasted text omitted] please"),
        ("[Pasted text #1 +42 lines]", "[pasted text omitted]"),
        (
            "look <pasted_content id=2>unclosed\nmore",
            "look <pasted_content id=2>unclosed\nmore",
        ),
        (
            "why does the hook emit <pasted_content when I paste? also fix the tests",
            "why does the hook emit <pasted_content when I paste? also fix the tests",
        ),
        (
            "a literal <pasted_content> tag, then more",
            "a literal <pasted_content> tag, then more",
        ),
        (
            "stray </pasted_content> close and more",
            "stray </pasted_content> close and more",
        ),
        (
            "why does <pasted_content> stay? <pasted_content>LOG</pasted_content> fix",
            "why does <pasted_content> stay? [pasted text omitted] fix",
        ),
        (
            "fix this <pasted_content>" + "x" * 1_000 + HookText.ELLIPSIS,
            "fix this [pasted text omitted]",
        ),
        (
            "fix this <pasted_content id=3>" + "x" * 1_000 + HookText.ELLIPSIS,
            "fix this [pasted text omitted]",
        ),
        (
            "[Pasted text #1 +20 lines]\n[Pasted text #2 +5 lines]\nnow fix it",
            "[pasted text omitted]\nnow fix it",
        ),
        (
            "[Pasted text #1 +2 lines] [Pasted text #2 +5 lines] now fix it",
            "[pasted text omitted] now fix it",
        ),
        ("", ""),
    ],
)
def test_the_typed_text_is_whole_and_only_a_marked_paste_becomes_the_note(
    raw: str, typed: str
) -> None:
    assert PromptText(raw).typed() == typed


def test_the_goal_words_may_still_shorten_what_the_typed_text_keeps() -> None:
    prompt = PromptText(_THIRTEEN)
    assert prompt.words == "a\nb\nc"
    assert prompt.typed() == _THIRTEEN

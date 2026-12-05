"""A prompt's own words: the task the person gave, apart from what they pasted."""

from __future__ import annotations

import pytest

from punt_vox.voxd.hook_prompt_text import PromptText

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
        ("1\n2\n3\n4\n5\n6\n7\n8\n9\n10\n11\n12\n13", ""),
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

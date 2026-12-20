"""Tests for punt_vox.core.ignore_text -- appending rules to a git ignore file."""

from __future__ import annotations

import pytest

from punt_vox.core.ignore_text import IgnoreText

_RULES = ("build/", "*.local.*")


def test_an_empty_file_gets_every_rule() -> None:
    assert IgnoreText("").with_rules(_RULES) == "build/\n*.local.*\n"


def test_text_that_lists_every_rule_comes_back_unchanged() -> None:
    text = "*.local.*\nbuild/\n"
    assert IgnoreText(text).with_rules(_RULES) is text


def test_only_missing_rules_are_appended_after_the_authors_own() -> None:
    assert IgnoreText("dist/\nbuild/\n").with_rules(_RULES) == (
        "dist/\nbuild/\n*.local.*\n"
    )


@pytest.mark.parametrize(
    "listed", ["build/", "/build/", "build/   ", "build/\r"], ids=repr
)
def test_a_rule_is_listed_under_either_spelling_and_with_trailing_spaces(
    listed: str,
) -> None:
    text = f"{listed}\n"
    assert IgnoreText(text).with_rules(("build/",)) == text


def test_a_leading_space_makes_a_different_rule() -> None:
    assert IgnoreText(" build/\n").with_rules(("build/",)) == " build/\nbuild/\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("dist/", "dist/\nbuild/\n"),
        ("dist/\r\n", "dist/\r\nbuild/\r\n"),
        ("dist/\r\nout/", "dist/\r\nout/\r\nbuild/\r\n"),
        ("dist/\r\nout/\r", "dist/\r\nout/\r\nbuild/\r\n"),
        ("dist/\nout/\r\n", "dist/\nout/\r\nbuild/\n"),
    ],
    ids=["no-eol", "crlf", "crlf-unterminated", "crlf-bare-cr", "first-eol-wins"],
)
def test_appended_lines_use_the_files_first_line_ending(
    text: str, expected: str
) -> None:
    assert IgnoreText(text).with_rules(("build/",)) == expected

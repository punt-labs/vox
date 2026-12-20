"""Tests for FoldedName: one spelling for every name a folding disk equates."""

from __future__ import annotations

import pytest

from punt_vox.core.folded_name import FoldedName

_DECOMPOSED_E = "é"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("notes.md", "NOTES.MD"),
        (".punt-labs/local/vox", ".PUNT-LABS/Local/VOX"),
        ("café.md", f"CAF{_DECOMPOSED_E.upper()}.md"),
        ("straße", "STRASSE"),
    ],
)
def test_spellings_a_folding_disk_equates_are_equal(left: str, right: str) -> None:
    assert FoldedName(left) == FoldedName(right)
    assert hash(FoldedName(left)) == hash(FoldedName(right))


def test_different_names_differ() -> None:
    assert FoldedName("notes.md") != FoldedName("notes.mdx")


def test_a_folded_name_is_not_equal_to_its_text() -> None:
    assert FoldedName("vox") != "vox"


def test_the_text_is_the_folded_spelling() -> None:
    assert FoldedName(f"Caf{_DECOMPOSED_E}").text == "café"


@pytest.mark.parametrize(
    ("directory", "path", "expected"),
    [
        ("Docs", "docs/notes.md", True),
        ("docs", "DOCS", True),
        ("doc", "docs/notes.md", False),
        ("docs/notes", "docs/notes.md", False),
        (".", "docs/notes.md", True),
    ],
)
def test_a_directory_contains_itself_and_what_lies_below_it(
    directory: str, path: str, expected: bool
) -> None:
    assert FoldedName(directory).contains(FoldedName(path)) is expected

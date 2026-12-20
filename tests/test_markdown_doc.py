"""Tests for the top-level ``@``-import classifier (``MarkdownDoc``)."""

from __future__ import annotations

import pytest

from punt_vox.plugins.claude_code.markdown_doc import MarkdownDoc

_VOX = "@.punt-labs/vox/CLAUDE.md"


def _doc(text: str) -> MarkdownDoc:
    """Return *text* as a document named CLAUDE.md."""
    return MarkdownDoc(text, "CLAUDE.md")


# ---------------------------------------------------------------------------
# contains / without on plain top-level lines
# ---------------------------------------------------------------------------


def test_empty_document_contains_nothing() -> None:
    doc = _doc("")
    assert (doc.occurrences(_VOX) > 0) is False
    assert doc.without(_VOX) == ""


def test_top_level_line_is_found_and_removed() -> None:
    text = f"# rules\n\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is True
    assert doc.without(_VOX) == "# rules\n\n"


def test_absent_line_is_a_no_op() -> None:
    text = "# rules\n\nkeep me\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False
    assert doc.without(_VOX) == text


def test_every_top_level_occurrence_is_removed() -> None:
    # A duplicate (a racing writer could leave one) collapses to zero.
    text = f"{_VOX}\n# rules\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is True
    assert doc.without(_VOX) == "# rules\n"


def test_match_is_terminator_insensitive() -> None:
    # A CRLF and a lone-CR host still match the terminator-free canonical string.
    for terminator in ("\r\n", "\r"):
        doc = _doc(f"# rules{terminator}{_VOX}{terminator}")
        assert (doc.occurrences(_VOX) > 0) is True
        assert doc.without(_VOX) == f"# rules{terminator}"


# ---------------------------------------------------------------------------
# fenced blocks — a real fence makes the line inert
# ---------------------------------------------------------------------------


def test_backtick_fenced_line_is_not_top_level() -> None:
    text = f"# rules\n\n```\n{_VOX}\n```\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False
    # An inert fenced copy is left byte-for-byte.
    assert doc.without(_VOX) == text


def test_tilde_fenced_line_is_not_top_level() -> None:
    text = f"# rules\n\n~~~\n{_VOX}\n~~~\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False
    assert doc.without(_VOX) == text


def test_info_string_opens_a_fence() -> None:
    text = f"# rules\n\n```markdown\n{_VOX}\n```\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False


def test_mismatched_inner_delimiter_is_content_not_a_close() -> None:
    # A ~~~ inside a ``` block does not close it; the import stays fenced.
    text = f"```\n~~~\n{_VOX}\n```\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False


def test_shorter_inner_delimiter_is_content_not_a_close() -> None:
    # A run of four backticks opens; a three-backtick line inside is content,
    # so the import between them is still fenced (inert).
    text = f"````\n```\n{_VOX}\n````\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False


def test_longer_close_delimiter_matches_shorter_open() -> None:
    # A three-backtick opener closes on a four-backtick run (>= the opener),
    # so a top-level import after the close is found.
    text = f"```\ncode\n````\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is True


# ---------------------------------------------------------------------------
# an unterminated opener runs to EOF, as in Claude Code's Markdown lexer
# ---------------------------------------------------------------------------


def test_import_after_an_unterminated_opener_is_fenced() -> None:
    text = f"# rules\n\n```text\nnot closed\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False
    assert doc.without(_VOX) == text
    with pytest.raises(ValueError, match="unclosed code fence"):
        doc.with_appended(_VOX)


def test_import_before_an_unterminated_opener_stays_top_level() -> None:
    text = f"{_VOX}\n```\nopen\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is True
    assert doc.without(_VOX) == f"```\nopen\n{_VOX}\n"


def test_a_mismatched_inner_delimiter_leaves_the_fence_open() -> None:
    doc = _doc(f"```\none\n~~~\ntwo\n{_VOX}\n")
    assert (doc.occurrences(_VOX) > 0) is False


def test_an_inline_triple_backtick_span_is_not_a_fence() -> None:
    doc = _doc(f"```example``` inline\n{_VOX}\n")
    assert (doc.occurrences(_VOX) > 0) is True
    assert doc.with_appended(_VOX).endswith(f"{_VOX}\n{_VOX}\n")


def test_a_balanced_document_appends_after_its_fence() -> None:
    doc = _doc("```\ncode\n```\n")
    assert doc.with_appended(_VOX) == f"```\ncode\n```\n{_VOX}\n"


# ---------------------------------------------------------------------------
# indented code blocks
# ---------------------------------------------------------------------------


def test_four_space_indented_line_is_not_top_level() -> None:
    text = f"# rules\n\n    {_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False
    assert doc.without(_VOX) == text


def test_tab_indented_line_is_not_top_level() -> None:
    text = f"# rules\n\n\t{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is False


def test_three_space_indent_is_still_top_level() -> None:
    # Up to three leading spaces is not an indented-code line (CommonMark).
    text = f"# rules\n\n   {_VOX}\n"
    doc = _doc(text)
    # The stored line has three leading spaces, so it is not equal net of
    # terminator to the bare canonical string -- an indented import is not the
    # canonical line. It is top-level but does not match the bare string.
    assert (doc.occurrences(f"   {_VOX}") > 0) is True


def test_indented_fence_delimiter_does_not_open_a_block() -> None:
    # A four-space-indented ``` is inert indented code, never a delimiter, so a
    # following column-0 import stays top-level.
    text = f"    ```\n{_VOX}\n"
    doc = _doc(text)
    assert (doc.occurrences(_VOX) > 0) is True


@pytest.mark.parametrize("tail", ["\t", "\u00a0"])
def test_only_spaces_may_follow_a_closing_run(tail: str) -> None:
    # Claude Code's lexer closes a block on trailing spaces only, so a tab or a
    # non-breaking space after the run leaves the block open through EOF.
    doc = _doc(f"~~~\n~~~{tail}\n{_VOX}\n")
    assert (doc.occurrences(_VOX) > 0) is False
    with pytest.raises(ValueError, match="unclosed"):
        doc.with_appended(_VOX)
    assert (_doc(f"~~~\n~~~  \n{_VOX}\n").occurrences(_VOX) > 0) is True


def test_an_info_tagged_fence_line_does_not_close_a_block() -> None:
    # An info string is valid on an opener only, so ```python inside a block is
    # content; the bare ``` below closes it and nothing is left open.
    doc = _doc(f"```\n```python\n{_VOX}\n```\n")
    assert (doc.occurrences(_VOX) > 0) is False
    doc.with_appended(_VOX)


def test_an_unclosed_fence_refusal_names_the_document() -> None:
    doc = MarkdownDoc("```\ncode\n", "repo/CLAUDE.local.md")
    with pytest.raises(ValueError, match=r"^repo/CLAUDE\.local\.md ends inside"):
        doc.with_inserted(_VOX)

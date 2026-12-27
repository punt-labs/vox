"""CommonMark inline marker locations in raw text."""

from punt_vox.daemon.speech._speech_markdown import _MarkdownOffsets


def test_match_backticks_after_block_quote_prefixes_and_crlf() -> None:
    text = "> Use `one\r\n> two` now"
    content = "Use `one\ntwo` now"
    offsets = _MarkdownOffsets(text)
    lines = offsets.line_boundaries()
    assert offsets.from_content(lines, content) == {
        content.index("`"): text.index("`"),
        content.rindex("`"): text.rindex("`"),
    }

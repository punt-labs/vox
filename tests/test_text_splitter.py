"""Tests for punt_vox.daemon.text_splitter."""

from __future__ import annotations

import pytest

from punt_vox.daemon.text_splitter import TextSplitter


class TestConstruction:
    @pytest.mark.parametrize("max_chars", [0, -1])
    def test_rejects_max_chars_below_one(self, max_chars: int) -> None:
        expected = f"max_chars must be >= 1, got {max_chars}"
        with pytest.raises(ValueError, match=expected):
            TextSplitter(max_chars)


class TestSentenceSplit:
    def test_short_text_no_split(self) -> None:
        assert TextSplitter(4096).split("Hello world.") == ["Hello world."]

    def test_exact_limit_no_split(self) -> None:
        text = "a" * 4096
        assert TextSplitter(4096).split(text) == [text]

    def test_sentence_boundary_split(self) -> None:
        # Two sentences that together exceed the limit.
        s1 = "A" * 50 + "."
        s2 = "B" * 50 + "."
        assert TextSplitter(60).split(f"{s1} {s2}") == [s1, s2]

    def test_multiple_sentence_accumulation(self) -> None:
        # Three short sentences: first two fit together, third forces new chunk.
        text = "One. Two. Three."
        result = TextSplitter(10).split(text)
        assert len(result) >= 2
        # All original text is preserved across chunks.
        assert "".join(result).replace(" ", "") == text.replace(" ", "")

    def test_word_boundary_fallback(self) -> None:
        # A single sentence exceeding the limit — no sentence breaks available.
        text = " ".join(["word"] * 20)  # 99 chars
        result = TextSplitter(30).split(text)
        assert len(result) > 1
        assert all(len(chunk) <= 30 for chunk in result)

    def test_empty_string(self) -> None:
        assert TextSplitter(4096).split("") == [""]

    def test_exclamation_and_question_splits(self) -> None:
        result = TextSplitter(8).split("Stop! Why? Because.")
        assert len(result) >= 2
        # Verify punctuation is preserved.
        combined = " ".join(result)
        assert "Stop!" in combined
        assert "Why?" in combined

    def test_trailing_punctuation_whitespace_no_empty_chunks(self) -> None:
        # re.split() can yield empty strings at boundaries; verify none leak through.
        assert all(TextSplitter(8).split("Hello. World. "))

    def test_all_chunks_within_limit(self) -> None:
        text = "short " + "x" * 50 + " words here"
        assert all(len(chunk) <= 20 for chunk in TextSplitter(20).split(text))


class TestWordSplit:
    """A sentence longer than the limit falls back to word boundaries."""

    def test_oversized_word_gets_character_split(self) -> None:
        text = "a" * 100
        result = TextSplitter(30).split(text)
        assert [len(chunk) for chunk in result] == [30, 30, 30, 10]
        assert "".join(result) == text

    def test_mixed_normal_and_oversized(self) -> None:
        text = "hello " + "x" * 50 + " world"
        result = TextSplitter(20).split(text)
        assert all(len(chunk) <= 20 for chunk in result)
        assert "".join(c.strip() for c in result) == text.replace(" ", "")

    def test_oversized_word_flushes_the_words_before_it(self) -> None:
        text = "one two " + "x" * 25
        assert TextSplitter(20).split(text) == ["one two", "x" * 20, "x" * 5]

    def test_words_fill_each_chunk_up_to_the_limit(self) -> None:
        text = "one two three four five six"
        assert TextSplitter(13).split(text) == ["one two three", "four five six"]

"""Where an em-dash-joined word turns literal, and what that costs to find out."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from punt_vox import _currency_dashed_word
from punt_vox._currency_dashed_word import DashedPiece
from punt_vox._currency_suffix import SuffixCurrency

_WordIndex = _currency_dashed_word._WordIndex  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    "piece",
    ["/tmp/x", "./a", "../a", "~/a", "C:\\dir", "https://ex.com/x", "a://b"],
)
def test_path_pieces(piece: str) -> None:
    assert DashedPiece.PATH.match(piece)


@pytest.mark.parametrize("piece", ["a/b", "and/or", "24/7", "1/2", "/", "~", "TCP/IP"])
def test_prose_slash_words_and_lone_marks_are_no_path(piece: str) -> None:
    assert DashedPiece.PATH.match(piece) is None


@pytest.mark.parametrize("piece", ["id:ref", "foo@bar", "12:30", "/tmp/x"])
def test_code_and_path_pieces_are_literal(piece: str) -> None:
    assert DashedPiece.LITERAL.match(piece)


@pytest.mark.parametrize("piece", ["a/b", "plain", "5€", "and/or"])
def test_prose_pieces_are_not_literal(piece: str) -> None:
    assert DashedPiece.LITERAL.match(piece) is None


@pytest.mark.parametrize(
    ("word", "offset"),
    [
        ("/tmp/x—5€", 0),
        ("(/tmp/x—5€)", 0),
        ("—/tmp/x—5€", 0),
        ("a/b—5€", 6),
        ("id:ref—5€", 6),
        ("ab—id:ref—5€", 9),
    ],
)
def test_literal_offset(word: str, offset: int) -> None:
    literal_offset = _WordIndex._literal_offset  # pyright: ignore[reportPrivateUsage]
    assert literal_offset(word, lambda _piece: False) == offset


class _Reads:
    """Count the classifier calls and the characters they are asked to read."""

    def __init__(self) -> None:
        self.calls = 0
        self.chars = 0

    def wrap(self, real: Callable[[str, Callable[[str], bool]], int]) -> object:
        def counted(word: str, is_blocked: Callable[[str], bool]) -> int:
            self.calls += 1
            self.chars += len(word)
            return real(word, is_blocked)

        return staticmethod(counted)


@pytest.mark.parametrize(
    ("text", "words"),
    [("a/b—5€ " * 2000, 2000), ("5€—" * 2000 + "a/b", 1)],
)
def test_each_word_is_classified_once(
    monkeypatch: pytest.MonkeyPatch, text: str, words: int
) -> None:
    reads = _Reads()
    real = _WordIndex._literal_offset  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(_WordIndex, "_literal_offset", reads.wrap(real))
    SuffixCurrency.move_signs(text, r"(?!)")
    assert (reads.calls, reads.chars) == (words, len(text.replace(" ", "")))


@pytest.mark.parametrize(
    "text",
    ["—" * 40000, "x" + "—" * 40000, "5€—" * 10000, "id:ref—5€—" * 5000],
)
def test_long_dash_runs_and_amount_lists_take_linear_time(text: str) -> None:
    start = time.perf_counter()
    SuffixCurrency.move_signs(text, r"(?!)")
    assert time.perf_counter() - start < 3

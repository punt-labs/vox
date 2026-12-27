"""Where an em-dash-joined word turns literal, and what that costs to find out."""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest

from punt_vox.daemon.speech._currency_dashed_word import DashedPiece, DashedWords
from punt_vox.daemon.speech._currency_moved import _SuffixCurrency


@pytest.mark.parametrize(
    "piece",
    [
        "/scratch/x",
        "./a",
        "../a",
        "~/a",
        "C:\\dir",
        "C:/dir",
        "https://ex.com/x",
        "a://b",
    ],
)
def test_path_pieces(piece: str) -> None:
    assert DashedPiece.PATH.match(piece)


@pytest.mark.parametrize("piece", ["a/b", "and/or", "24/7", "1/2", "/", "~", "TCP/IP"])
def test_prose_slash_words_and_lone_marks_are_no_path(piece: str) -> None:
    assert DashedPiece.PATH.match(piece) is None


@pytest.mark.parametrize("piece", ["id:ref", "foo@bar", "12:30", "/scratch/x"])
def test_code_and_path_pieces_are_literal(piece: str) -> None:
    assert DashedPiece.LITERAL.match(piece)


@pytest.mark.parametrize("piece", ["a/b", "plain", "5€", "and/or"])
def test_prose_pieces_are_not_literal(piece: str) -> None:
    assert DashedPiece.LITERAL.match(piece) is None


@pytest.mark.parametrize(
    ("word", "offset"),
    [
        ("/scratch/x—5€", 0),
        ("(/scratch/x—5€)", 0),
        ("—/scratch/x—5€", 0),
        ("a/b—5€", 6),
        ("id:ref—5€", 6),
        ("ab—id:ref—5€", 9),
    ],
)
def test_literal_offset(word: str, offset: int) -> None:
    literal_offset = DashedWords._literal_offset  # pyright: ignore[reportPrivateUsage]
    assert literal_offset(word, _SuffixCurrency.blocks) == offset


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
    [
        ("a/b—5€ " * 2000, 2000),
        ("5€—" * 2000 + "a/b", 1),
        ("—" * 40000, 0),
        ("x" + "—" * 40000, 0),
        ("5€—" * 10000, 1),
        ("id:ref—5€—" * 5000, 1),
    ],
)
def test_each_word_is_classified_once(
    monkeypatch: pytest.MonkeyPatch, text: str, words: int
) -> None:
    reads = _Reads()
    real = DashedWords._literal_offset  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(DashedWords, "_literal_offset", reads.wrap(real))
    _SuffixCurrency(r"(?!)").move_signs(text)
    chars = len(text.replace(" ", "")) if words else 0
    assert (reads.calls, reads.chars) == (words, chars)


def test_a_text_with_no_em_dash_is_never_indexed() -> None:
    text = "pay 5€ now " * 1000
    words = DashedWords(text, _SuffixCurrency.blocks, r"(?!)")
    match = re.search(r"(?P<boundary>)5€", text)
    assert match is not None
    assert not words.is_joined(match)
    assert words._spans == ()  # pyright: ignore[reportPrivateUsage]


def _is_literal(text: str, tag_pattern: str = r"(?!)") -> bool:
    words = DashedWords(text, _SuffixCurrency.blocks, tag_pattern)
    match = re.search(r"(?P<boundary>(?<![^\s—])|\[\w+\])(?P<amount>\d+€)\Z", text)
    assert match is not None
    return words.is_literal(match)


@pytest.mark.parametrize(
    ("text", "literal"),
    [
        ("x—(/scratch/price)—5€", True),
        ("x—:—5€", True),
        ("id:ref—7€", True),
        ("id:ref[sighs]—7€", False),
        ("5€[sighs]—7€", False),
        ("5€[sighs]7€", False),
        ("foo—[pause]5€", False),
    ],
)
def test_a_tag_ends_a_word_so_a_piece_before_it_blocks_nothing_after(
    text: str, literal: bool
) -> None:
    assert _is_literal(text, r"\[\w+\]") is literal

"""A trailing sign moves only when its amount is then spoken."""

from __future__ import annotations

import itertools
import re

import pytest

from punt_vox.normalize import SpeechText

_RAW_SIGN_BEFORE_DIGIT = re.compile(r"[€$£¥₹₩₽]\d")


def _speak(text: str, *, expressive: bool = False) -> str:
    return SpeechText.for_synthesis(text, expressive=expressive)


@pytest.mark.parametrize(
    "text",
    [
        "wait—5€/—x",
        "5€/—x",
        "wait—5£/—x",
        "wait—5€%—x",
        "ok:\\x—5€",
        "foo@bar—5€",
        "12:30—5€",
        "Price—5€​—x",
    ],
)
def test_a_sign_that_cannot_convert_is_left_where_it_was(text: str) -> None:
    assert _speak(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("wait—5€ Million euros", "wait—5 Million euros"),
        ("5 million€ euros", "5 million euros"),
        ("x—5€—/", "x—5 euros—"),
        ("5€/", "5 euros"),
        ("5€%", "5 euros"),
    ],
)
def test_units_already_named_and_lone_marks(text: str, expected: str) -> None:
    assert _speak(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("../prices—5€", "../prices—5€"),
        ("(/tmp/price—5€)", "/tmp/price—5€"),
        ("—/tmp/price—5€—final.csv", "/tmp/price—5€—final.csv"),
        ("id:ref—5€", "id:ref—5€"),
        ("5\u201310 thousand€", "5 to 10 thousand euros"),
        ("5€/month's", "5 euros per month's"),
        ("5€/mónth", "5 euros per mónth"),
        ("5€/month[pause]later", "5 euros per month later"),
        ("€-5/month—2€—ok", "minus 5 euros per month—2 euros—ok"),
    ],
)
def test_wrappers_ranges_rates_and_code_pieces(text: str, expected: str) -> None:
    assert _speak(text) == expected


def test_a_tag_inside_a_path_word_never_moves_the_sign() -> None:
    text = "/tmp/price—part[pause]5€—final.csv"
    assert "€5" not in _speak(text)


_PIECES = (
    "5€",
    "5$",
    "10£",
    "5 million€",
    "5€/month",
    "5€/",
    "5€%",
    "5€​",
    "a/b",
    "and/or",
    "/tmp/x",
    "ok:\\x",
    "foo@bar",
    "https://e.com/x",
    "~/a",
    "/",
    "~",
    "wait",
    "[pause]",
)


def _dashed_words() -> list[str]:
    pairs = itertools.product(_PIECES, repeat=2)
    triples = itertools.product(("wait", "a/b", "foo@bar"), _PIECES, _PIECES)
    return ["—".join(parts) for parts in itertools.chain(pairs, triples)]


@pytest.mark.parametrize("expressive", [False, True])
def test_no_trailing_sign_is_moved_and_left_unspoken(expressive: bool) -> None:
    raw = [
        (word, out)
        for word in _dashed_words()
        if _RAW_SIGN_BEFORE_DIGIT.search(out := _speak(word, expressive=expressive))
    ]
    assert raw == []

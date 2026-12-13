"""A trailing sign moves only when its amount is then spoken."""

from __future__ import annotations

import itertools
import re
from unittest import mock

import pytest

from punt_vox._currency_suffix import SuffixCurrency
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
        ("wait—5€ Million euros", "wait—5€ Million euros"),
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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The 5€ won by Anna", "The 5 euros won by Anna"),
        ("She bet 5$ won the race", "She bet 5 dollars won the race"),
        ("5€ pounds of flour", "5 euros pounds of flour"),
        ("It cost 5€ dollar-for-dollar", "It cost 5 euros dollar-for-dollar"),
        ("5€—5€ won", "5 euros—5 euros won"),
        ("5€ euros", "5 euros"),
        ("5$ dollars", "5 dollars"),
        ("5€ won\u2019t cover it", "5 euros won\u2019t cover it"),
        ("5€ won't cover it", "5 euros won't cover it"),
        ("5€:—2€", "5 euros:—2 euros"),
        ("x—#5€—y", "x—#5€—y"),
    ],
)
def test_only_the_signs_own_unit_word_blocks_the_move(text: str, expected: str) -> None:
    assert _speak(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "5€/month—/tmp/x",
        "5€/month—https://x.y",
        "5€.—/tmp/x",
        "5€—/tmp/x",
    ],
)
def test_a_path_after_a_rate_or_closing_mark_keeps_the_word_literal(
    text: str,
) -> None:
    assert _speak(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "x—​12€",
        "x—‍12€",
        "x—­12€",
        "x—﻿12€",
        "x—5€́",
        "é—́5£",
    ],
)
@pytest.mark.parametrize("expressive", [False, True])
def test_invisible_and_combining_marks_never_leave_a_raw_moved_sign(
    text: str, expressive: bool
) -> None:
    out = _speak(text, expressive=expressive)
    assert out == text or not re.search(r"[€$£][^\w\s]*\d", out)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5€—x:6€", "5 euros—x:6€"),
        ("a—5€—x:6€", "a—5 euros—x:6€"),
    ],
)
def test_a_spoken_piece_does_not_block_the_literal_after_it(
    text: str, expected: str
) -> None:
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
    "5€ won",
    "5$ pounds",
    "5€ dollar",
    "x​12€",
)
_SIGNS = re.compile(r"[€$£¥₹₩₽]")
_SPOKEN_UNITS = re.compile(r"\b(?:euros?|dollars?|pounds?)\b", re.IGNORECASE)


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


@pytest.mark.parametrize("expressive", [False, True])
def test_every_sign_is_spoken_or_left_as_written(expressive: bool) -> None:
    # A sign that was spoken became one unit word; one that stayed is still there.
    # A spaced scale after a literal piece is split into tokens before its sign is
    # seen, so it is outside this invariant.
    lost = [
        word
        for word in _dashed_words()
        if "million€" not in word
        if len(_SIGNS.findall(word))
        != len(_SIGNS.findall(out := _speak(word, expressive=expressive)))
        + len(_SPOKEN_UNITS.findall(out))
        - len(_SPOKEN_UNITS.findall(word))
    ]
    assert lost == []


def _keep_signs(prose: str, _tag_pattern: str) -> str:
    return prose


def _unmoved(text: str, *, expressive: bool) -> str:
    """Speak *text* with the sign mover switched off: the behavior to fall back to."""
    with mock.patch.object(SuffixCurrency, "move_signs", _keep_signs):
        return _speak(text, expressive=expressive)


@pytest.mark.parametrize("expressive", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "5-10€—20€",
        "20€—$TBD—2€",
        "5€/année—2€",
        "x—(/tmp/price)—5€",
    ],
)
def test_a_word_whose_moved_sign_stays_unspoken_is_left_as_it_was(
    text: str, expressive: bool
) -> None:
    assert _speak(text, expressive=expressive) == _unmoved(text, expressive=expressive)


@pytest.mark.parametrize("expressive", [False, True])
def test_a_spaced_scale_before_a_dash_leaves_no_raw_moved_sign(
    expressive: bool,
) -> None:
    assert not _RAW_SIGN_BEFORE_DIGIT.search(
        _speak("5 million€—2€", expressive=expressive)
    )


_EXOTIC_PIECES = (
    "5€",
    "5-10€",
    "$TBD",
    "5 million€",
    "5€/année",
    "5€/année",
    "(/tmp/price)",
    "[pause]",
    "20€",
    "$5/month",
    "foo@bar",
    "id:ref",
    "a/b",
    "wait",
)


def _exotic_words() -> list[str]:
    """Every pair and triple of pieces, and every 11th chain of four."""
    quads = itertools.islice(itertools.product(_EXOTIC_PIECES, repeat=4), 0, None, 11)
    chains = itertools.chain(
        itertools.product(_EXOTIC_PIECES, repeat=2),
        itertools.product(_EXOTIC_PIECES, repeat=3),
        quads,
    )
    return ["—".join(chain) for chain in chains]


@pytest.mark.parametrize("expressive", [False, True])
def test_a_moved_sign_is_never_left_unspoken_in_any_chain(expressive: bool) -> None:
    worse = [
        word
        for word in _exotic_words()
        if len(_RAW_SIGN_BEFORE_DIGIT.findall(_speak(word, expressive=expressive)))
        > len(_RAW_SIGN_BEFORE_DIGIT.findall(_unmoved(word, expressive=expressive)))
    ]
    assert worse == []

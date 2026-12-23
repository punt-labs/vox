"""Trailing-sign amounts beside em dashes are spoken, paths stay literal."""

from __future__ import annotations

import pytest

from punt_vox.daemon.speech.normalize import SpeechText


def _speak(text: str, *, expressive: bool = False) -> str:
    return SpeechText(text).for_synthesis(expressive=expressive)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5€—10€", "5 euros—10 euros"),
        ("5€—$1million", "5 euros—1 million dollars"),
        ("$5/month—2€", "5 dollars per month—2 euros"),
        ("€5/month—2€—x", "5 euros per month—2 euros—x"),
        ("5€/month—2€", "5 euros per month—2 euros"),
        ("5€/a/b—2€", "5 euros per a per b—2 euros"),
        ("5€/month", "5 euros per month"),
        ("x—5€/month", "x—5 euros per month"),
    ],
)
def test_amounts_beside_em_dashes(text: str, expected: str) -> None:
    assert _speak(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a/b—5€", "a/b—5 euros"),
        ("x/y—10$", "x/y—10 dollars"),
        ("and/or—5€", "and/or—5 euros"),
        ("it was and/or—5€", "it was and/or—5 euros"),
        ("1/2—5€", "1/2—5 euros"),
        ("24/7—5€", "24/7—5 euros"),
        ("ab—c/d—5€", "ab—c/d—5 euros"),
        ("5€/month—a/b—2€", "5 euros per month—a/b—2 euros"),
        ("foo—5€—bar/baz.csv", "foo—5 euros—bar/baz.csv"),
        ("pay—5 million€", "pay—5 million euros"),
        ("5 million€", "5 million euros"),
    ],
)
def test_slash_words_are_prose_so_their_amounts_convert(
    text: str, expected: str
) -> None:
    assert _speak(text) == expected


def test_a_scaled_amount_beside_a_slash_word_converts() -> None:
    assert "5 million euros" in _speak("I/O—5 million€")


@pytest.mark.parametrize(
    "path",
    [
        "/scratch/price—5€—final.csv",
        "https://ex.com/x—5€",
        "~/a—5€",
        "./a—5€",
        "C:\\dir—5€",
        "5€—/scratch/x",
    ],
)
def test_paths_joined_by_em_dashes_stay_literal(path: str) -> None:
    assert _speak(path) == path


@pytest.mark.parametrize(
    ("expressive", "expected"),
    [
        (False, "1 million dollars—5 euros 2 million euros"),
        (True, "1 million dollars—5 euros [pause] 2 million euros"),
    ],
)
def test_tag_between_euro_amounts_keeps_them_apart(
    expressive: bool, expected: str
) -> None:
    text = "$1million—5€[pause]€2million"
    assert _speak(text, expressive=expressive) == expected

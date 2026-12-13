"""Trailing-sign amounts beside em dashes are spoken, paths stay literal."""

from __future__ import annotations

import pytest

from punt_vox.normalize import SpeechText


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5€—10€", "5 euros—10 euros"),
        ("5€—$1million", "5 euros—1 million dollars"),
        ("$5/month—2€", "5 dollars per month—2 euros"),
        ("€5/month—2€—x", "5 euros per month—2 euros—x"),
        ("/tmp/price—5€—final.csv", "/tmp/price—5€—final.csv"),
        ("a/b—5€", "a/b—5"),
    ],
)
def test_amounts_beside_em_dashes(text: str, expected: str) -> None:
    assert SpeechText.for_synthesis(text, expressive=False) == expected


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
    assert SpeechText.for_synthesis(text, expressive=expressive) == expected

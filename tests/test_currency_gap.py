"""Scales join amounts, and amounts stay apart where a stripped tag would join them."""

import pytest

from punt_vox.daemon.speech._currency_gap import respace_amounts
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE


def _respace(prose: str) -> str:
    return respace_amounts(prose, VIBE_TAG_RE.pattern)


@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        ("$1[pause]€2", "$1 [pause]€2"),
        ("($1)[pause](€2)", "($1) [pause](€2)"),
        ('"$1."[pause]"€2"', '"$1." [pause]"€2"'),
        ("$1[pause][pause]€2", "$1 [pause][pause]€2"),
        ("$5.[pause]-€2", "$5. [pause]-€2"),
        ("$1 million[pause](€2 million)", "$1million [pause](€2million)"),
        ("cost—€2 billion", "cost—€2billion"),
    ],
)
def test_amounts_are_joined_to_scales_and_kept_apart(prose: str, expected: str) -> None:
    assert _respace(prose) == expected


@pytest.mark.parametrize(
    "prose",
    [
        "$1-[pause]$2",
        "$1[pause]-$2",
        "$1[pause]\u2013€2",
        "$1[pause]then",
        "$1 [pause] €2",
        "x$1[pause]€2",
        "$1[pause]5",
        "$1 millionaire",
        "1 million[pause]2 million",
    ],
)
def test_ranges_words_and_spaced_tags_stay(prose: str) -> None:
    assert _respace(prose) == prose

"""Prose amount canonicalization before money rendering."""

import pytest

from punt_vox.daemon.speech._currency_prose import ProseCurrency
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE


@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        ("(+5¥), \u2212.5£.", "(+¥5), \u2212£.5."),
        ("₹5 5₹ 5₩ 5₽", "₹5 ₹5 ₩5 ₽5"),
        ("€1,50 1,50€ ,50€ /scratch/5€", "€1,50 €1,50 ,50€ /scratch/5€"),
        ("5k€ 5€/month 5€-10€", "5k€ €5/month 5€-10€"),
        ("/scratch/price—5€—final.csv a/b—5€", "/scratch/price—5€—final.csv a/b—€5"),
    ],
)
def test_prefix_suffix_amounts(prose: str, expected: str) -> None:
    assert ProseCurrency(None).canonical(prose) == expected


@pytest.mark.parametrize(
    ("spaced", "attached"),
    [
        ("$1 million-[pause]$2 million", "$1million-[pause]$2million"),
        ("$1 million[pause]€2 million", "$1million [pause]€2million"),
        ("$1 million[pause]2€", "$1million [pause]€2"),
        ("$1 million[pause](€2 million)", "$1million [pause](€2million)"),
        ('"$1 million"[pause]"€2 million"', '"$1million" [pause]"€2million"'),
        ("($1 million)[pause]€2 million", "($1million) [pause]€2million"),
        ("5.50€ million", "€5.50million"),
        ("$1 million—€2 billion", "$1million—€2billion"),
        ("$1 million—enough", "$1million—enough"),
    ],
)
def test_scale_join_preserves_amount_boundaries(spaced: str, attached: str) -> None:
    assert ProseCurrency(VIBE_TAG_RE).canonical(spaced) == attached


@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        ("It costs 5€—cheap", "It costs €5—cheap"),
        ("12.50$—ok", "$12.50—ok"),
        ("x—5€ ok", "x—€5 ok"),
        ("5€—", "€5—"),
        ("a/b—5€—c", "a/b—€5—c"),
    ],
)
def test_trailing_sign_beside_em_dash(prose: str, expected: str) -> None:
    assert ProseCurrency(None).canonical(prose) == expected


@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        ("[pause]5€—x", "[pause]€5—x"),
        ("5€—[pause]x", "€5— [pause]x"),
    ],
)
def test_trailing_sign_beside_em_dash_and_tag(prose: str, expected: str) -> None:
    assert ProseCurrency(VIBE_TAG_RE).canonical(prose) == expected

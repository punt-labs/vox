"""Amounts inside one prose token, between em dashes and wrappers."""

import pytest

from punt_vox.daemon.speech._speech_punctuation import _CurrencyPhrase


def _speak(core: str) -> str:
    return _CurrencyPhrase(core).speak()


@pytest.mark.parametrize(
    ("core", "spoken"),
    [
        ("$5", "5 dollars"),
        ("cost—€2billion", "cost—2 billion euros"),
        ("(€2billion),—$5", "2 billion euros,—5 dollars"),
        ("$5\u2019s", "5 dollars"),
        ("$5/process\u2019s", "5 dollars per process\u2019s"),
        ("$1/bus's", "1 dollar per bus's"),
    ],
)
def test_amounts_are_spoken(core: str, spoken: str) -> None:
    assert _speak(core) == spoken


@pytest.mark.parametrize(
    "core",
    ["cost—value", "/scratch/price—$1million", "a:b—$5", "—", "()"],
)
def test_tokens_without_spoken_money_stay(core: str) -> None:
    assert _speak(core) == core


@pytest.mark.parametrize(
    ("core", "expected"),
    [
        ("£.50\u20131.25/user/month", "0.50 to 1.25 pounds per user per month"),
        ("-₹5/घंटा", "minus 5 rupees per घंटा"),
        ("$1million", "1 million dollars"),
        ("€1\u2013£2", "1 euro to 2 pounds"),
        ("$5/2", "$5/2"),
        ("$5—great", "5 dollars—great"),
        ("$1million—_€2million", "1 million dollars—2 million euros"),
        ("$1's", "1 dollar's"),
        ("$5's", "5 dollars"),
        ("$5/process\u2019s", "5 dollars per process\u2019s"),
        ("$1/bus's", "1 dollar per bus's"),
        ("$5.50's", "5 dollars and 50 cents"),
        ("cost—€2billion", "cost—2 billion euros"),
        ("$1million—(€2billion", "1 million dollars—2 billion euros"),
        ("€2billion),—$5", "2 billion euros,—5 dollars"),
        ("https://example.org/price—$1million", "https://example.org/price—$1million"),
        ("/scratch/price—$1million", "/scratch/price—$1million"),
    ],
)
def test_speak_prose_amounts(core: str, expected: str) -> None:
    assert _CurrencyPhrase(core).speak() == expected

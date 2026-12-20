"""Amounts inside one prose token, between em dashes and wrappers."""

import pytest

from punt_vox.daemon.speech._currency_phrase import CurrencyPhrase


def _speak(core: str) -> str:
    return CurrencyPhrase.speak(core)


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
    ["cost—value", "/tmp/price—$1million", "a:b—$5", "—", "()"],
)
def test_tokens_without_spoken_money_stay(core: str) -> None:
    assert _speak(core) == core

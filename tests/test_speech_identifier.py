"""Tests for :class:`SpeechIdentifier` and its pronounceable-acronyms asset."""

from __future__ import annotations

import importlib.resources

import pytest

from punt_vox.daemon.speech._speech_identifier import SpeechIdentifier

_ASSET = SpeechIdentifier.from_asset()


def _asset_words() -> list[str]:
    text = (
        importlib.resources.files("punt_vox.assets")
        .joinpath("pronounceable-acronyms.txt")
        .read_text(encoding="utf-8")
    )
    return [line for line in text.splitlines() if not line.startswith("#")]


def test_asset_holds_one_plain_uppercase_word_per_line() -> None:
    words = _asset_words()

    assert words
    assert all(word.isupper() and word.isalpha() for word in words)
    assert len(words) == len(set(words))


@pytest.mark.parametrize("word", ["OK", "JSON", "RETRY", "RUBY"])
def test_pronounceable_words_are_left_whole(word: str) -> None:
    assert _ASSET.spell_acronym(word) == word


def test_every_asset_word_is_left_whole() -> None:
    assert [_ASSET.spell_acronym(w) for w in _asset_words()] == (_asset_words())


@pytest.mark.parametrize(
    ("token", "spoken"),
    [
        ("HTTP", "H T T P"),
        ("API", "A P I"),
        ("TOOLONG", "TOOLONG"),
        ("A", "A"),
        ("V2", "V2"),
        ("lower", "lower"),
    ],
)
def test_spell_acronym(token: str, spoken: str) -> None:
    assert _ASSET.spell_acronym(token) == spoken


@pytest.mark.parametrize(
    ("token", "spoken"),
    [
        ("read_config", "read configuration"),
        ("MAX_RETRY", "MAX RETRY"),
        ("getMAXValue", "get MAX value"),
        ("INIT", "initialize"),
        ("parseHTTPResponse", "parse H T T P response"),
        ("foo2bar", "foo 2 bar"),
        ("stderr", "standard error"),
        ("CPU", "C P U"),
        ("plain", "plain"),
    ],
)
def test_speak(token: str, spoken: str) -> None:
    assert _ASSET.speak(token) == spoken


def test_injected_words_replace_the_asset() -> None:
    identifier = SpeechIdentifier(["HTTP"])

    assert identifier.spell_acronym("HTTP") == "HTTP"
    assert identifier.spell_acronym("JSON") == "J S O N"

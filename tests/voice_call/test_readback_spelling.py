"""Tests for :class:`ReadBackSpelling`: every digit and symbol spoken as words."""

from __future__ import annotations

import re

import pytest

from punt_vox.voxd.voice_call.readback_spelling import ReadBackSpelling


def _words(text: str) -> tuple[str, ...]:
    """The word sequence a reader hears: what is left once punctuation is dropped."""
    return tuple(re.sub(r"[\W_]+", " ", ReadBackSpelling.of(text).casefold()).split())


@pytest.mark.parametrize(
    ("text", "spelled"),
    [
        ("1", "one"),
        ("12", "twelve"),
        ("20", "twenty"),
        ("21", "twenty one"),
        ("100", "one hundred"),
        ("1779", "one thousand seven hundred seventy nine"),
        ("20000", "twenty thousand"),
        ("007", "digits zero zero seven"),
        ("0", "zero"),
        ("1234567", "digits one two three four five six seven"),
        ("1.5", "one point five"),
        ("0.05", "zero point digits zero five"),
        ("1,000", "one comma digits zero zero zero"),
        ("50%", "fifty percent"),
        ("$100", "dollar sign one hundred"),
        ("-5", "minus five"),
        ("+5", "plus five"),
        ("a<b", "a less than b"),
        ("a>b", "a greater than b"),
        ("a=b", "a equals b"),
        ("items[0]", "items left bracket zero right bracket"),
        ("Thread 1: go", "thread one go"),
        ("PL-1779", "pl one thousand seven hundred seventy nine"),
        ("e-mail", "e mail"),
        ("twenty-one", "twenty one"),
        ("foo.py", "foo dot py"),
        ("12:30", "twelve colon thirty"),
        ("a/b", "a slash b"),
        ("me@x", "me at sign x"),
        ("5-3", "five dash three"),
    ],
)
def test_digits_and_symbols_are_spelled_as_words(text: str, spelled: str) -> None:
    assert " ".join(_words(text)) == spelled


def test_sentence_punctuation_stays_as_it_is() -> None:
    assert ReadBackSpelling.of("Yes, that works. Really? Fine!") == (
        "Yes, that works. Really? Fine!"
    )
    assert ReadBackSpelling.of("wait... ok") != "wait... ok"


def test_the_spelled_forms_that_differ_in_meaning_are_pairwise_different() -> None:
    inputs = [
        "20", "21", "20000", "007", "7", "items[0]", "items[1]", "50%", "50",
        "$100", "100", "-5", "5", "-.5", ".5", "$.50", "50.%", "1,000", "1000",
        "1.5", "15", "1,5", "a<b", "a b", "+5", "5-3", "53", "5 3",
    ]  # fmt: skip
    spelled = [_words(text) for text in inputs]
    assert len(set(spelled)) == len(inputs), sorted(
        (words, text) for words, text in zip(spelled, inputs, strict=True)
    )


@pytest.mark.parametrize(
    "text",
    [
        "Record this answer for the session: 12 of 50% at $5.",
        "Thread 1: should it be -.5 or 007?",
        "items[0] < items[1] && a|b ~ c^d {x} (y) #tag @me \\ / * ` _",
        f"{chr(0x663)} and {chr(0x661)}{chr(0x662)} and {chr(0xFF15)}",
        "cost: €5, £6, ¥7 — fine… ok",
        "e=mc^2; 1,000.50 and 3.14.15",
    ],
)
def test_a_spelled_readback_has_no_digit_and_no_meaningful_symbol(text: str) -> None:
    spelled = ReadBackSpelling.of(text)
    assert not any(c.isdigit() for c in spelled), spelled
    assert not re.search(r"[\[\](){}<>=$%&|~^@#\\/*`_+]", spelled), spelled


def test_a_symbol_with_a_unicode_name_is_spelled_by_it() -> None:
    assert "section sign" in ReadBackSpelling.of("see § 4")


def test_a_character_with_no_name_is_refused_with_a_plain_error() -> None:
    with pytest.raises(ValueError, match="cannot be read aloud"):
        ReadBackSpelling.of("a\x00b")


def test_the_real_calls_question_is_spelled_so_the_agents_words_match() -> None:
    spelled = ReadBackSpelling.of(
        'It is about the question "Thread 1: should the stale cache result fix '
        'go in now, the way Devin suggests, with a failing test first?".'
    )
    assert 'question "Thread one: should the stale' in spelled


@pytest.mark.parametrize(
    ("text", "spelled"),
    [
        ("rm -rf .", "rm dash rf dot"),
        ("cd ../", "cd dot dot slash"),
        ("cd ./", "cd dot slash"),
        ("a..b", "a dot dot b"),
        ("a.b", "a dot b"),
        ("wait... ok", "wait dot dot dot ok"),
        ("what?!", "what question mark exclamation mark"),
        ("so,, then", "so comma comma then"),
        ("v1.2", "v one point two"),
        ("v12", "v twelve"),
        ("go .", "go dot"),
        ("(see this.)", "left parenthesis see this dot right parenthesis"),
    ],
)
def test_a_stop_that_carries_meaning_is_named(text: str, spelled: str) -> None:
    assert " ".join(_words(text)) == spelled


@pytest.mark.parametrize(
    "text",
    [
        "Yes. That works.",
        "Really?",
        "First, second; third: done!",
        'He said "stop." Then left.',
        "ok.",
    ],
)
def test_a_single_sentence_ending_stop_is_left_as_punctuation(text: str) -> None:
    assert ReadBackSpelling.of(text) == text


def test_stops_that_differ_in_meaning_spell_to_different_words() -> None:
    inputs = ["../", "./", "rm -rf .", "rm -rf", "a..b", "a.b", "v1.2", "v12", "a b"]
    spelled = {_words(text) for text in inputs}
    assert len(spelled) == len(inputs)


@pytest.mark.parametrize(
    ("text", "spelled"),
    [
        ("007", "digits zero zero seven"),
        ("0 0 7", "zero zero seven"),
        ("1234567", "digits one two three four five six seven"),
        ("1 2 3 4 5 6 7", "one two three four five six seven"),
        ("12", "twelve"),
        ("1 2", "one two"),
        ("1,2", "one comma two"),
        ("v1.2", "v one point two"),
        ("v12", "v twelve"),
        ("12:30", "twelve colon thirty"),
    ],
)
def test_the_boundaries_between_digit_runs_and_words_are_unambiguous(
    text: str, spelled: str
) -> None:
    assert " ".join(_words(text)) == spelled


_TABLE = [
    "20", "21", "20000", "007", "0 0 7", "7", "items[0]", "items[1]", "50%", "50",
    "$100", "100", "-5", "5", "-.5", ".5", "$.50", "50.%", "1,000", "1000",
    "1.5", "15", "1,5", "a<b", "a b", "+5", "5-3", "53", "5 3", "1 2", "12", "1,2",
    "v1.2", "v12", "../", "./", "rm -rf .", "rm -rf", "a..b", "a.b", "1234567",
    "1 2 3 4 5 6 7", "12:30", "12 30", "1230", "3.14", "314", "3.1 4", "x=1", "x 1",
    "a/b", "a|b", "a&b", "#1", "1#", "@a", "a@", "0", "00", "0 0", "1.0",
    "1.00", "10", "0.5", "00.5", "-0.5", "-0.05", "e-mail", "5%", "%5",
]  # fmt: skip


def test_no_two_different_inputs_in_the_table_spell_to_the_same_words() -> None:
    # Full injectivity over natural text is impossible and not the goal: "and" can
    # be written "&", "slash" "/", "plus" "+" and "point" a decimal mark, and
    # whitespace and a silent sentence stop are not told apart. A person hears the
    # same meaning either way, and the note records what was heard in words. What
    # must hold is that digits, signs, symbols, stops and number boundaries never
    # collapse into each other, which this table checks pairwise.
    seen: dict[tuple[str, ...], str] = {}
    for text in _TABLE:
        words = _words(text)
        assert words not in seen, (text, seen[words])
        seen[words] = text

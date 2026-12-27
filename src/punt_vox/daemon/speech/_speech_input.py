"""Preserve standalone comparisons before normalizing speech words."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import NamedTuple

from punt_vox.daemon.speech._currency_grammar import SCALES, UNITS, CurrencyGrammar
from punt_vox.daemon.speech._currency_prose import canonical_amounts
from punt_vox.daemon.speech._inline_code import InlineCode
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE, LinkSpan
from punt_vox.daemon.speech._speech_markdown import SpeechMarkdown

_SPOKEN = {
    "<": "less than",
    ">": "greater than",
    "<=": "less than or equal to",
    ">=": "greater than or equal to",
    "==": "equal to",
    "!=": "not equal to",
}
_WORD_RE = re.compile(r"\S+")
_STANDALONE_RE = re.compile(rf"(?<!\S)(?:{'|'.join(map(re.escape, _SPOKEN))})(?!\S)")
_VIBED_WORD_RE = re.compile(
    rf"(?P<tag>{VIBE_TAG_RE.pattern})|(?:(?!{VIBE_TAG_RE.pattern})\S)+"
)
_QUOTE_PREFIX = r"(?:(?:[-+*]|\d{1,9}[.)])[ \t]+|>[ \t]*)*>"
_QUOTE_RE = re.compile(rf"[ \t]*{_QUOTE_PREFIX}")
_VIBED_QUOTE_RE = re.compile(
    rf"[ \t]*(?:{VIBE_TAG_RE.pattern}[^\S\r\n]+)*{_QUOTE_PREFIX}"
)
_OPERAND_RE = re.compile(r"[^\s<>!=]+")
_WRAPPERS = """'"`()[]{}*_.,;:?!\u2018\u2019\u201c\u201d"""
_NUMBER_RE = re.compile(r"[-+\u2212]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?%?")
_RADIX_RE = re.compile(r"0(?:[xX][\da-fA-F]+|[bB][01]+|[oO][0-7]+)")
_CURRENCY_RE = re.compile(f"[{''.join(UNITS)}]")


class _Word(NamedTuple):
    value: str
    start: int
    end: int


def prepare_speech_input(text: str, *, vibed: bool = False) -> str:
    """Rewrite Markdown labels, amounts, and same-line comparison operators.

    Markdown separators are not treated as operators. *text* carries expressive
    tags when *vibed*.
    """
    prepared = _spell_around_links(text, vibed=vibed)
    return InlineCode(prepared).rewrite_currency(vibed=vibed)


def _spell_around_links(text: str, *, vibed: bool) -> str:
    if "](" not in text:
        return _spell_text(text, vibed=vibed)
    parts: list[str] = []
    cursor = 0
    depth = 0
    follows_link = False
    for start, end, change in _link_edges(text, vibed=vibed):
        parts.append(
            _spell_segment(
                text[cursor:start],
                vibed=vibed,
                label=depth > 0,
                follows_link=follows_link,
                precedes_link=change > 0,
            )
        )
        parts.append(text[start:end])
        cursor = end
        depth += change
        follows_link = change < 0
    parts.append(_spell_segment(text[cursor:], vibed=vibed, follows_link=follows_link))
    return "".join(parts)


def _link_edges(text: str, *, vibed: bool) -> list[tuple[int, int, int]]:
    return sorted(
        edge
        for span in SpeechMarkdown(text, vibed=vibed).spans()
        if isinstance(span, LinkSpan)
        for edge in (
            (*span.prefix, 1),
            (span.label_end, span.end, -1),
        )
    )


def _spell_segment(
    text: str,
    *,
    vibed: bool,
    follows_link: bool,
    label: bool = False,
    precedes_link: bool = False,
) -> str:
    # Mark link boundaries without adding whitespace around attached operators.
    prefix = "..." if follows_link else ""
    suffix = "..." if precedes_link else ""
    spelled = _spell_text(f"{prefix}{text}{suffix}", vibed=vibed, label=label)
    return spelled[len(prefix) : len(spelled) - len(suffix)]


def _spell_text(text: str, *, vibed: bool, label: bool = False) -> str:
    return "".join(
        _spell_line(line, vibed=vibed, label=label, inline_start=label and i == 0)
        for i, line in enumerate(text.splitlines(keepends=True))
    )


def _spell_line(line: str, *, vibed: bool, label: bool, inline_start: bool) -> str:
    if not any(mark in line for mark in "<>=!"):
        return line
    vibed = vibed and not label
    start = 0 if inline_start else _quote_end(line, vibed=vibed)
    return _spell_operators(line, _word_matches(line, start, vibed=vibed, label=label))


def _spell_operators(line: str, words: list[_Word]) -> str:
    parts: list[str] = []
    cursor = 0
    for index in _operators([word.value for word in words]):
        word = words[index]
        parts.extend((line[cursor : word.start], _SPOKEN[word.value]))
        cursor = word.end
    return "".join(parts) + line[cursor:]


def _quote_end(line: str, *, vibed: bool) -> int:
    quote = (_VIBED_QUOTE_RE if vibed else _QUOTE_RE).match(line)
    return quote.end() if quote else 0


def _word_matches(line: str, start: int, *, vibed: bool, label: bool) -> list[_Word]:
    words: list[_Word] = []
    for word in _untagged_words(line, start, vibed=vibed):
        if words and _extends_amount(words[-1].value, word[0]):
            previous = words.pop()
            words.append(
                _Word(f"{previous.value} {word[0]}", previous.start, word.end())
            )
        else:
            words.append(_comparison_word(line, word, label=label))
    return words


def _untagged_words(line: str, start: int, *, vibed: bool) -> Iterator[re.Match[str]]:
    if not vibed:
        return _WORD_RE.finditer(line, start)
    words = _VIBED_WORD_RE.finditer(line, start)
    return (word for word in words if word["tag"] is None)


def _comparison_word(line: str, word: re.Match[str], *, label: bool) -> _Word:
    value = word[0]
    if label and (bracketed := VIBE_TAG_RE.fullmatch(value)):
        value = bracketed[1]
    elif value in _SPOKEN and _STANDALONE_RE.match(line, word.start()) is None:
        value = ""
    return _Word(value, word.start(), word.end())


def _extends_amount(amount: str, word: str) -> bool:
    scale = word.strip(_WRAPPERS).split("/", 1)[0].lower()
    return len(scale) > 1 and scale in SCALES and _is_currency(f"{amount} {word}")


def _operators(words: list[str]) -> Iterator[int]:
    index = 1
    while index < len(words) - 1:
        if words[index] in _SPOKEN:
            end = _chain_end(words, index + 2)
            yield from _chain_operators(words, index, end)
            index = end - 1
        index += 1


def _chain_end(words: list[str], index: int) -> int:
    while index < len(words) - 1 and words[index] in _SPOKEN:
        index += 2
    return index


def _chain_operators(words: list[str], start: int, end: int) -> Iterator[int]:
    indices = range(start, end, 2)
    if _anchored_operands(words[start - 1 : end : 2]):
        yield from indices
    else:
        yield from (index for index in indices if _compound_comparison(words, index))


def _compound_comparison(words: list[str], index: int) -> bool:
    return len(words[index]) == 2 and all(
        _is_operand(value) for value in (words[index - 1], words[index + 1])
    )


def _anchored_operands(operands: list[str]) -> bool:
    # Bare angles need a numeric anchor and no prose-like operands in the chain.
    has_number = False
    for operand in operands:
        if not _is_operand(operand):
            return False
        value = operand.strip(_WRAPPERS)
        if _is_numeric(value):
            has_number = True
        elif len(value) != 1 or not value.isalpha():
            return False
    return has_number


def _is_numeric(value: str) -> bool:
    return bool(
        _NUMBER_RE.fullmatch(value) or _RADIX_RE.fullmatch(value) or _is_currency(value)
    )


def _is_currency(value: str) -> bool:
    if _CURRENCY_RE.search(value) is None:
        return False
    amount = canonical_amounts(value.strip(_WRAPPERS), None)
    return CurrencyGrammar(amount).prose_pattern().fullmatch(amount) is not None


def _is_operand(value: str) -> bool:
    if " " in value:
        return _is_currency(value)
    return (
        _OPERAND_RE.fullmatch(value.rstrip(_WRAPPERS)) is not None
        and VIBE_TAG_RE.fullmatch(value) is None
        and any(char.isalnum() for char in value)
    )

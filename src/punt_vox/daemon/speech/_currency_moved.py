"""Move trailing currency signs only where the renderer will then speak them."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import cache, lru_cache, partial
from itertools import chain, pairwise, starmap
from typing import NamedTuple, Self, final

from punt_vox.daemon.speech._currency_amount import CurrencyAmount
from punt_vox.daemon.speech._currency_dashed_word import (
    EM_DASH,
    DashedPiece,
    DashedWords,
)
from punt_vox.daemon.speech._currency_gap import respace_amounts
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar
from punt_vox.daemon.speech._currency_patterns import CurrencyPatterns
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE
from punt_vox.daemon.speech._speech_punctuation import SpeechPunctuation

_SIGN = re.compile(f"[{''.join(UNITS)}]")
# The names the renderer speaks for a sign: the whole unit and its minor unit.
_UNIT_WORD = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(word)
        for word in (
            *chain.from_iterable(UNITS.values()),
            *CurrencyAmount.minor_unit_words(),
        )
    )
    + r")\b",
    re.IGNORECASE,
)
# A sign the renderer left in front of its digits, as in €20 or €.50.
_RAW_PREFIX = re.compile(f"[{''.join(UNITS)}]\\.?\\d[\\d.,]*")
_WORD = re.compile(r"\S+")
# The token after a dashed word joins it only when it opens with a written scale.
_NEXT = re.compile(rf"{CurrencyGrammar.SPACED_SCALE}\S*")
# A rendering of a longer word is not kept: the cache holds words that repeat.
_CACHEABLE_CHARS = 256


_SYMBOLS = "".join(UNITS)
_TRAILING_PUNCTUATION = rf"(?:[^\w\s`{_SYMBOLS}]|_)*"
_DASH = "[-\\u2013]"
_LETTER = (
    "(?:[^\\W\\d_]|[\\u0300-\\u036f\\u1ab0-\\u1aff\\u1dc0-\\u1dff\\u20d0-\\u20ff])"
)
# Slash-joined units after the sign, as in 5€/month, then an optional possessive.
_RATE = f"(?:/{_LETTER}++)*(?:['\\u2019][sS])?"
# Marks that may close an amount before an em dash and still let it be spoken.
_CLOSING_MARKS = f"[{DashedPiece.CLOSING_MARKS}]*"
_OPENING_MARKS = re.compile(f"[{DashedPiece.OPENING_MARKS}]*")
_TAIL = re.compile(rf"[^\s{EM_DASH}]*")
_GAP = CurrencyGrammar.HORIZONTAL_GAP.pattern


def _is_hidden(before: str, mark: str) -> bool:
    """Report a mark the renderer cannot see, as opposed to an accent on a letter.

    Format characters and accents on nothing are hidden; an accent that follows a
    letter belongs to a rate word the renderer accepts.
    """
    kind = unicodedata.category(mark)
    if kind == "Cf":
        return True
    on_word = before.isalpha() or unicodedata.category(before) == "Mn"
    return kind == "Mn" and not on_word


def _named_unit(symbol: str) -> str:
    """Refuse a sign whose own unit word follows it, as in 5€ euros."""
    unit = "|".join(UNITS[symbol])
    return (
        rf"(?<={re.escape(symbol)})"
        rf"(?!{_GAP}(?:(?i:{CurrencyGrammar.WRITTEN_SCALES}){_GAP})?"
        rf"(?i:{unit})\b(?!['\u2019]\w))"
    )


def _own_unit(symbol: str) -> str:
    """Match the unit word right after its own sign, as in the euros of 5€ euros."""
    unit = "|".join(UNITS[symbol])
    return rf"(?<={re.escape(symbol)}){_GAP}(?i:{unit})\b(?!['\u2019]\w)"


# Moving the sign before an amount that names its unit would say the unit twice,
# so the unit is consumed: the moved sign speaks it. A unit after a written scale
# is left alone, and the sign stays.
_NAMED_UNIT = "(?:" + "|".join(map(_named_unit, UNITS)) + ")"
_OWN_UNIT = "(?P<unit>" + "|".join(map(_own_unit, UNITS)) + ")"
_PREFIX_RANGE = CurrencyGrammar("").spaced_prose_pattern()


@final
class _SuffixCurrency:
    """Canonicalize trailing signs using the prefix range grammar as authority."""

    __slots__ = ("_tag",)
    _tag: str

    def __new__(cls, tag_pattern: str) -> Self:
        """Move signs at prose boundaries and at the tags *tag_pattern* matches."""
        self = super().__new__(cls)
        self._tag = tag_pattern
        return self

    @staticmethod
    def amount_pattern(symbols: str) -> str:
        """Match suffix amounts and candidate ranges before a trailing sign."""
        decimal, number = CurrencyPatterns.EURO_DECIMAL, CurrencyPatterns.NUMBER
        sign, dotted = CurrencyPatterns.SIGN, CurrencyPatterns.DOTTED
        # An em dash is a boundary between pieces, never part of the wrappers.
        return (
            rf"(?P<leading>_*[^\w\s~/.,`{symbols}{EM_DASH}]*?)"
            rf"(?P<sign>{sign}?)(?P<amount>{decimal}(?=€|{_DASH})|{number})"
            rf"(?P<range_end>{_DASH}(?:{decimal}|{dotted}|{number}))?"
            rf"(?P<scale>{CurrencyGrammar.SPACED_SCALE})?"
            rf"(?P<symbol>[{symbols}])"
        )

    def move_signs(self, prose: str) -> str:
        """Move suffix signs at prose and tag boundaries."""
        tag_pattern = self._tag
        boundary = rf"(?P<boundary>(?<![^\s{EM_DASH}])|{tag_pattern})"
        words = DashedWords(prose, self.blocks, tag_pattern)
        return re.sub(
            rf"{boundary}{self.amount_pattern(_SYMBOLS)}(?:{_OWN_UNIT}|{_NAMED_UNIT})"
            rf"(?:(?P<before_tag>{_RATE}{_TRAILING_PUNCTUATION})"
            rf"(?=(?:{tag_pattern})+(?:\w|[.,]\d|{EM_DASH}))"
            rf"|(?={_RATE}(?:{_TRAILING_PUNCTUATION}(?:(?!\S)|{tag_pattern})"
            rf"|{_CLOSING_MARKS}{EM_DASH})))",
            partial(self._prefix_amount, words),
            prose,
        )

    @classmethod
    def blocks(cls, piece: str) -> bool:
        """Report a piece that leaves the amounts after it as written."""
        if cls._is_spoken(piece):
            return False
        literal = DashedPiece.LITERAL.match(piece) is not None
        return literal or CurrencyGrammar.SIGN_AFTER_AMOUNT.search(piece) is not None

    @classmethod
    def _prefix_amount(cls, words: DashedWords, match: re.Match[str]) -> str:
        if cls._keeps_place(words, match):
            return match[0]
        leading = match.expand(r"\g<boundary>\g<leading>")
        before_tag = match["before_tag"]
        trailing = "" if before_tag is None else f"{before_tag} "
        gap = cls._tag_gap(match)
        return f"{gap}{leading}{cls._prefix_form(match)}{trailing}"

    @staticmethod
    def _tag_gap(match: re.Match[str]) -> str:
        """Return a space when a tag deleted before a prefix sign would glue words."""
        before = match.string[max(match.start() - 1, 0) : match.start()]
        return " " if match["boundary"] and before.strip() else ""

    @staticmethod
    def _prefix_form(match: re.Match[str]) -> str:
        return match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>\g<scale>")

    @classmethod
    def _keeps_place(cls, words: DashedWords, match: re.Match[str]) -> bool:
        """Report a match whose sign must stay where it is.

        A word joined by em dashes is rendered piece by piece, so its sign moves
        only when the moved piece is one the renderer will speak.
        """
        if words.is_literal(match) or cls._is_foreign_range(match):
            return True
        return words.is_joined(match) and not cls._is_renderable(match)

    @classmethod
    def _is_foreign_range(cls, match: re.Match[str]) -> bool:
        """Report a candidate range that the prefix grammar would not accept."""
        if not match["range_end"]:
            return False
        return _PREFIX_RANGE.fullmatch(cls._prefix_form(match)) is None

    @staticmethod
    def _is_renderable(match: re.Match[str]) -> bool:
        """Report wrappers the renderer strips, with no hidden marks beside the sign."""
        tail = next(_TAIL.finditer(match.string, match.end()))[0]
        marks = " " + (match["before_tag"] or "") + tail
        hidden = any(starmap(_is_hidden, pairwise(marks)))
        return _OPENING_MARKS.fullmatch(match["leading"]) is not None and not hidden

    @classmethod
    def _is_spoken(cls, piece: str) -> bool:
        """Report a piece the renderer speaks whole once its sign has moved."""
        amount = cls._spoken_piece().fullmatch(piece)
        return (
            amount is not None
            and _OPENING_MARKS.fullmatch(amount["leading"]) is not None
        )

    @classmethod
    @cache
    def _spoken_piece(cls) -> re.Pattern[str]:
        """Match a piece whose trailing sign moves when an em dash follows it."""
        return re.compile(rf"{cls.amount_pattern(_SYMBOLS)}{_RATE}{_CLOSING_MARKS}")


class _Rendering(NamedTuple):
    """What a rendering did with the currency signs of its input."""

    raw: Counter[str]  # amounts left with a prefix sign, as written
    lost: int  # signs neither spoken nor kept


def _renderings(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    """Render *text* with its tags split, and with its tags deleted."""
    if len(text) > _CACHEABLE_CHARS:
        return _render(text, tag_pattern)
    return _render_cached(text, tag_pattern)


@lru_cache(maxsize=1024)
def _render_cached(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    return _render(text, tag_pattern)


def _render(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    text = respace_amounts(text, tag_pattern)
    split, deleted = (
        _rendering(variant)
        for variant in (VIBE_TAG_RE.sub(" ", text), VIBE_TAG_RE.sub("", text))
    )
    return split, deleted


def _rendering(text: str) -> _Rendering:
    spoken = " ".join(
        core + suffix
        for core, suffix in (SpeechPunctuation(word).split() for word in text.split())
    )
    kept = len(_SIGN.findall(spoken)) + len(_UNIT_WORD.findall(spoken))
    return _Rendering(
        Counter(_RAW_PREFIX.findall(spoken)), len(_SIGN.findall(text)) - kept
    )


def move_trailing_signs(prose: str, tag_pattern: str) -> str:
    """Move trailing signs, each dashed word verified by the renderer.

    *tag_pattern* is the tag grammar, or one that never matches. The mover
    predicts what the renderer will do. Rendering the moved word proves it: if the
    moved word shows an amount with a raw prefix sign that the unmoved word did
    not, or loses a sign the unmoved word kept, the prediction was wrong and that
    word stays exactly as written. Text between such words moves as usual.
    """
    mover = _SuffixCurrency(tag_pattern)
    parts: list[str] = []
    cursor = 0
    for word in _WORD.finditer(prose):
        if _is_worse(prose, word, mover, tag_pattern):
            parts += (mover.move_signs(prose[cursor : word.start()]), word[0])
            cursor = word.end()
    parts.append(mover.move_signs(prose[cursor:]))
    return "".join(parts)


def _is_worse(
    prose: str, word: re.Match[str], mover: _SuffixCurrency, tag_pattern: str
) -> bool:
    """Report whether moving signs in a dashed word renders it worse.

    The next token is included: a spaced scale ("5 million€") moves its sign
    across the boundary.
    """
    if EM_DASH not in word[0]:
        return False
    following = _NEXT.match(prose, word.end())
    before = prose[word.start() : (following or word).end()]
    after = mover.move_signs(before)
    return after != before and _renders_worse(before, after, tag_pattern)


def _renders_worse(before: str, after: str, tag_pattern: str) -> bool:
    pairs = zip(
        _renderings(after, tag_pattern), _renderings(before, tag_pattern), strict=True
    )
    return any(now.raw - was.raw or now.lost > was.lost for now, was in pairs)

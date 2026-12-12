"""When two different words are a recognizer's slip, and when a changed word."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Final, Self, final

__all__ = ["WordSlip"]

_SHORT_WORD: Final = 5  # Words this short or shorter must look more alike.
_SHORT_BAR: Final = 0.8
_LONG_BAR: Final = 0.7
# Words whose change alters no instruction; any other differing word is content.
_FUNCTION_WORDS: Final = frozenset(
    {"a", "an", "the", "to", "of", "in", "on", "at", "as", "and", "or", "so"}
    | {"is", "it", "that", "this", "for", "with", "but"}
)
# Words that name a value: swapping one for another changes what was asked, however
# alike they are spelled.
_VALUES: Final = frozenset(
    {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
    | {"january", "february", "march", "april", "may", "june", "july", "august"}
    | {"september", "october", "november", "december"}
    | {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight"}
    | {"nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen"}
    | {"sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty"}
    | {"fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand"}
)


@final
class WordSlip:
    """A spoken word and the word heard in its place."""

    __slots__ = ("_heard", "_said")
    _said: str
    _heard: str

    def __new__(cls, said: str, heard: str) -> Self:
        """Pair the *said* word with what was *heard*."""
        self = super().__new__(cls)
        self._said = said
        self._heard = heard
        return self

    def __repr__(self) -> str:
        """Return the constructor call that rebuilds this pair."""
        return f"WordSlip({self._said!r}, {self._heard!r})"

    def is_noise(self) -> bool:
        """Return whether the heard word is the spoken word, garbled.

        A digit anywhere, or two different names of a day, month or number,
        is a changed value: never noise, however close the spelling. Other
        words must be spelled alike, and a short word more alike than a long.
        """
        said, heard = self._said, self._heard
        if said == heard or {said, heard} <= _FUNCTION_WORDS:
            return True
        if self.is_changed_value():
            return False
        bar = _SHORT_BAR if min(len(said), len(heard)) <= _SHORT_WORD else _LONG_BAR
        return SequenceMatcher(None, said, heard).ratio() >= bar

    def is_changed_value(self) -> bool:
        """Return whether the pair differs in a digit or in a named value."""
        has_digit = any(c.isdigit() for c in self._said + self._heard)
        return has_digit or (self._said in _VALUES and self._heard in _VALUES)

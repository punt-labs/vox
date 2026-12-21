"""Render parsed amounts as currency units."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Self, final

from punt_vox.daemon.speech._currency_grammar import SCALES, UNITS
from punt_vox.daemon.speech._currency_patterns import CurrencyPatterns

SPOKEN_SIGNS = {"-": "minus ", "\u2212": "minus ", "+": "plus ", "": ""}
_MINOR_UNITS = {"$": ("cent", "cents"), "€": ("cent", "cents"), "£": ("penny", "pence")}


@final
class CurrencyAmount:
    """Render one amount with its scale, minor units, or unsigned range end."""

    __slots__ = ("_match",)
    _match: re.Match[str]

    def __new__(cls, match: re.Match[str]) -> Self:
        """Render amounts from the matched currency expression."""
        self = super().__new__(cls)
        self._match = match
        return self

    @staticmethod
    def minor_unit_words() -> tuple[str, ...]:
        """Return every spoken name of a minor unit, such as cents and pence."""
        return tuple(word for words in _MINOR_UNITS.values() for word in words)

    def speak(self, prefix: str = "") -> str:
        """Speak the main or endpoint amount in the matched expression."""
        match, cls = self._match, CurrencyAmount
        symbol, amount, sign = CurrencyPatterns(match).prose_fields(prefix)
        word = match[prefix + "word"] or ""
        scale = SCALES.get(word.lower(), "")
        suffix = "" if scale else word
        span = self._speak_bare_end()
        if scale or span:
            parts = (cls._spoken_number(amount), scale, span, UNITS[symbol][1])
            money = " ".join(filter(None, parts))
        else:
            money = cls._speak_unscaled(symbol, amount)
        return " ".join(filter(None, (SPOKEN_SIGNS[sign] + money, suffix)))

    def _speak_bare_end(self) -> str:
        match, cls = self._match, CurrencyAmount
        if not (end := CurrencyPatterns(match).bare_end()):
            return ""
        end_scale = SCALES.get((match["bare_scale"] or match["word"] or "").lower(), "")
        return " ".join(filter(None, ("to", cls._spoken_number(end), end_scale)))

    @classmethod
    def _speak_unscaled(cls, symbol: str, amount: str) -> str:
        whole, _, fraction = amount.partition(".")
        if symbol in _MINOR_UNITS and 1 <= len(fraction) <= 2:
            return cls._speak_decimal(symbol, whole, fraction)
        is_one = not fraction and Decimal(amount.replace(",", "")) == 1
        return f"{cls._spoken_number(amount)} {UNITS[symbol][not is_one]}"

    @staticmethod
    def _speak_decimal(symbol: str, whole: str, fraction: str) -> str:
        major = Decimal(whole.replace(",", "") or "0")
        unit = UNITS[symbol][major != 1]
        minor = int(fraction.ljust(2, "0"))
        if not minor:
            return f"{whole or '0'} {unit}"
        minor_unit = _MINOR_UNITS[symbol][minor != 1]
        if not major:
            qualifier = "euro " if symbol == "€" else ""
            return f"{minor} {qualifier}{minor_unit}"
        return f"{whole} {unit} and {minor} {minor_unit}"

    @staticmethod
    def _spoken_number(amount: str) -> str:
        return "0" + amount if amount.startswith(".") else amount

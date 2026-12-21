"""Numeric and sign-position patterns for attached currency."""

from __future__ import annotations

import re
from typing import Self, final


@final
class CurrencyPatterns:
    """Build money patterns without extending currency notation in code."""

    __slots__ = ("_match",)
    _match: re.Match[str]

    def __new__(cls, match: re.Match[str]) -> Self:
        """Read the fields of one currency expression *match*."""
        self = super().__new__(cls)
        self._match = match
        return self

    SIGN = r"[-+\u2212]"
    _WHOLE = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
    DOTTED = r"\d{1,3}(?:\.\d{3})+"
    _EURO_FRACTION = r",\d{2}(?!\d|[.,]\d)"
    EURO_DECIMAL = rf"(?:{DOTTED}|{_WHOLE}){_EURO_FRACTION}"
    _PREFIX_AMOUNT = (
        rf"(?P<{{p}}sign_before>{SIGN})?"
        r"(?P<{p}symbol>{symbol})"
        rf"(?({{p}}sign_before)|(?P<{{p}}sign_after>{SIGN})?)"
        r"(?P<{p}amount>{number})"
    )
    NUMBER = rf"{_WHOLE}(?:\.\d+)?|\.\d+"
    BARE_RANGE = (
        rf"(?:\u2013|-(?(comma_decimal)|(?(euro)(?={EURO_DECIMAL})|(?!))))"
        rf"(?P<bare_end>(?(euro)(?P<bare_euro>{EURO_DECIMAL}"
        rf"|(?(dotted){DOTTED}(?!\d|[.,]\d)|(?!)))|(?!))|{NUMBER})"
    )

    def prose_fields(self, prefix: str) -> tuple[str, str, str]:
        """Read the currency symbol, canonical number, and sign."""
        match = self._match
        amount, decimal = match.group(prefix + "amount", prefix + "comma_decimal")
        sign = "".join(
            filter(None, match.group(prefix + "sign_before", prefix + "sign_after"))
        )
        return match[prefix + "symbol"], self._canonical(amount, decimal), sign

    def bare_end(self) -> str:
        """Read the canonical number for a range end with no currency sign."""
        match = self._match
        return self._canonical(match["bare_end"] or "", match["bare_euro"])

    @staticmethod
    def _canonical(number: str, euro_number: str | None) -> str:
        if euro_number is None:
            return number
        return ".".join(part.replace(".", ",") for part in euro_number.rsplit(",", 1))

    @classmethod
    def code_amount(cls, symbols: str) -> str:
        """Match prefix amounts in code using the original number grammar."""
        return cls._PREFIX_AMOUNT.format(p="", symbol=f"[{symbols}]", number=cls.NUMBER)

    @classmethod
    def prose_amount(cls, symbols: str, prefix: str = "") -> str:
        """Allow a comma decimal only when the euro symbol was matched."""
        symbol = rf"(?P<{prefix}euro>€)|[{symbols.replace('€', '')}]"
        return cls._PREFIX_AMOUNT.format(
            p=prefix,
            symbol=symbol,
            number=rf"{cls._euro_prose_number(prefix)}|{cls.NUMBER}",
        )

    @classmethod
    def _euro_prose_number(cls, prefix: str) -> str:
        decimal = (
            rf"(?:(?P<{prefix}dotted>{cls.DOTTED})|{cls._WHOLE}){cls._EURO_FRACTION}"
        )
        return rf"(?({prefix}euro)(?P<{prefix}comma_decimal>{decimal})|(?!))"

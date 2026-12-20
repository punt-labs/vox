"""Spell the currency signs in a code token literally."""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox.daemon.speech._currency_amount import SPOKEN_SIGNS
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar


@final
class CodeCurrencySign:
    """One code token whose amounts are read as a sign and a number, not money."""

    __slots__ = ("_token",)
    _token: str

    def __new__(cls, token: str) -> Self:
        """Hold *token*, a code token that may carry currency-signed amounts."""
        self = super().__new__(cls)
        self._token = token
        return self

    def spoken(self) -> str:
        """Return the token with each code currency sign spelled literally."""
        return CurrencyGrammar.CODE_AMOUNT.sub(
            CodeCurrencySign._speak_sign, self._token
        )

    @staticmethod
    def _speak_sign(match: re.Match[str]) -> str:
        symbol, amount = match.group("symbol", "amount")
        before, after = match.group("sign_before", "sign_after")
        unit, _ = UNITS[symbol]
        left = " " if match.string[match.start() - 1 : match.start()].isalnum() else ""
        right = " " if match.string[match.end() : match.end() + 1].isalnum() else ""
        return (
            f"{left}{SPOKEN_SIGNS[before or '']}{unit} sign "
            f"{SPOKEN_SIGNS[after or '']}{amount}{right}"
        )

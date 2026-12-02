"""Spell the currency signs in a code token literally."""

from __future__ import annotations

import re
from typing import final

from punt_vox._currency_amount import SPOKEN_SIGNS
from punt_vox._currency_grammar import UNITS, CurrencyGrammar


@final
class CodeCurrencySign:
    """Say a code amount's sign and number instead of reading it as money."""

    @classmethod
    def speak(cls, token: str) -> str:
        """Spell code currency signs literally within a token."""
        return CurrencyGrammar.CODE_AMOUNT.sub(cls._speak_sign, token)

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

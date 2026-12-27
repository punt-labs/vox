"""Spell the currency signs in a code token literally."""

from __future__ import annotations

import re

from punt_vox.daemon.speech._currency_amount import SPOKEN_SIGNS
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar


def spell_code_signs(token: str) -> str:
    """Return *token* with each currency sign spelled literally, not as money."""
    return CurrencyGrammar.CODE_AMOUNT.sub(_speak_sign, token)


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

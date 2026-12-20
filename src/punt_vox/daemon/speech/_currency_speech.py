"""Render monetary expressions and literal currency signs for speech."""

from __future__ import annotations

import re
from typing import final

from punt_vox.daemon.speech._currency_code_sign import CodeCurrencySign
from punt_vox.daemon.speech._currency_phrase import CurrencyPhrase


@final
class CurrencySpeech:
    """Render parsed amounts as money in prose and literally in code."""

    @staticmethod
    def prose_pattern(text: str) -> re.Pattern[str]:
        """Recognize prose amounts before stripping punctuation."""
        return CurrencyPhrase.pattern(text)

    @staticmethod
    def speak_prose(core: str) -> str:
        """Render each amount between em dashes; leave the token if none is money."""
        return CurrencyPhrase.speak(core)

    @staticmethod
    def speak_code(token: str) -> str:
        """Spell code currency signs literally within a token."""
        return CodeCurrencySign(token).spoken()

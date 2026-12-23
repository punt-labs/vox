"""Speak the amounts in one prose token, including those set off by em dashes."""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox.daemon.speech._currency_amount import CurrencyAmount
from punt_vox.daemon.speech._currency_dashed_word import DashedPiece
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar

_OPENING = re.compile(f"[{DashedPiece.OPENING_MARKS}]*")
_CLOSING = re.compile(f"[{DashedPiece.CLOSING_MARKS}]*\\Z")
_PROSODY = frozenset(".,?!:;")
# A path, URL, or code piece before an em dash makes the rest of the token
# part of it, so money after it stays literal.
_SIGN_PIECE = re.compile(rf"[{''.join(UNITS)}]")
# A possessive after a unit that already ends in "s" is spoken as the plural
# alone ("$5's worth" reads "5 dollars worth"); every other phrase keeps it.
_SIBILANT_PLURALS = frozenset(
    {"cents", *(plural for _, plural in UNITS.values() if plural.endswith("s"))}
)


@final
class CurrencyPhrase:
    """Render each amount in a prose token and keep the words between them."""

    __slots__ = ("_core",)
    _core: str

    def __new__(cls, core: str) -> Self:
        """Speak the amounts in the prose token *core*."""
        self = super().__new__(cls)
        self._core = core
        return self

    def pattern(self) -> re.Pattern[str]:
        """Recognize prose amounts before stripping punctuation."""
        return CurrencyGrammar(self._core).prose_pattern()

    def speak(self) -> str:
        """Render each amount between em dashes; leave the token if none is money.

        Wrappers around an amount between em dashes are dropped as they are at
        the edges of a token, and its trailing prosody marks are kept.
        """
        core, cls = self._core, CurrencyPhrase
        pattern = self.pattern()
        pieces = core.split("—")
        spoken: list[str] = []
        for piece in pieces:
            if match := cls._amount(pattern, piece):
                spoken.append(cls._render(match) + cls._prosody(match))
            elif cls._is_literal(piece):
                break
            else:
                spoken.append(piece)
        if spoken == pieces[: len(spoken)]:
            return core
        return "—".join(spoken + pieces[len(spoken) :])

    @staticmethod
    def _is_literal(piece: str) -> bool:
        """Report a path, URL or code piece, which keeps the money after it literal."""
        return DashedPiece.LITERAL.match(piece) is not None or bool(
            _SIGN_PIECE.search(piece)
        )

    @staticmethod
    def _amount(pattern: re.Pattern[str], piece: str) -> re.Match[str] | None:
        start = _OPENING.match(piece)
        end = _CLOSING.search(piece)
        if start is None or end is None or end.start() <= start.end():
            return None
        return pattern.fullmatch(piece, start.end(), end.start())

    @staticmethod
    def _prosody(match: re.Match[str]) -> str:
        """Keep the prosody marks among the wrappers that close a piece's amount."""
        return "".join(filter(_PROSODY.__contains__, match.string[match.end() :]))

    @staticmethod
    def _render(match: re.Match[str]) -> str:
        spoken = CurrencyAmount(match).speak()
        if match["end_symbol"]:
            spoken += f" to {CurrencyAmount(match).speak('end_')}"
        rates = match["rates"]
        possessive = match["possessive"] or ""
        if not rates and spoken.rsplit(" ", 1)[-1] in _SIBILANT_PLURALS:
            possessive = ""
        return spoken + rates.replace("/", " per ") + possessive

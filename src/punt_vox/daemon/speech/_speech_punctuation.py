"""Preserve amount semantics and prosody while stripping other symbols."""

from __future__ import annotations

import re
import unicodedata
from typing import Self, final

from punt_vox.daemon.speech._currency_amount import CurrencyAmount
from punt_vox.daemon.speech._currency_dashed_word import EM_DASH, DashedPiece
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar

_VARIATION_SELECTOR_RE = re.compile(r"[\uFE00-\uFE0F\U000E0100-\U000E01EF]")
_FILE_PATH_RE = re.compile(r"^[~/.]?/")
_SIGNS = frozenset(UNITS)
_PROSODY_PUNCTUATION = frozenset(".,?!:;\u2014\u2013")
_SYMBOL_NAME_RE = re.compile(
    r"(.*[-/,])?(_*[A-Z](?=#)|\w*[^\W\d_](?=\+\+))(#|\+\+)([\W_]*)"
)
_SPOKEN_MARKS = {"#": "sharp", "++": "plus plus"}
_NUMBER = r"[-\u2212]?(?:\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d[\d,]*(?:\.\d+)?|\.\d+)"
_NUMERIC_PERCENT_RE = re.compile(
    rf"\A{_NUMBER}(?:%?[-\u2013]{_NUMBER})?%(?:[^\w%]|_)*\Z"
)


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
class _CurrencyPhrase:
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
        core, cls = self._core, _CurrencyPhrase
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


class SpeechPunctuation:
    """Separate spoken semantics from punctuation in a speech token."""

    __slots__ = ("_token",)
    _token: str

    def __new__(cls, token: str) -> Self:
        """Separate the whitespace-delimited speech *token*."""
        self = super().__new__(cls)
        self._token = token
        return self

    def split(self) -> tuple[str, str]:
        """Return spoken core and prosody suffix for a whitespace-delimited token.

        Leading punctuation is discarded except file path and identifier prefixes
        (``~/._``), a numeric minus, and signed or unsigned currency amounts.
        Trailing non-prosody symbols are discarded to avoid synthesis artifacts,
        except the ``#`` and ``++`` that name languages such as C# and C++, and
        a ``%`` after a number, which is spoken as "percent".
        """
        token, cls = self._token, SpeechPunctuation
        money = rf"{_CurrencyPhrase(token).pattern().pattern}[\W_]*(?:$|—)"
        leading = rf"^(?:[-\u2212]{{2,}}|(?!(?:{money}|[-\u2212]\.?\d))[^\w~/.])+"
        core_candidate = re.sub(leading, "", token)
        if named := _SYMBOL_NAME_RE.fullmatch(core_candidate):
            joined, name, mark, raw_suffix = named.groups(default="")
            return f"{joined}{name} {_SPOKEN_MARKS[mark]}", cls._prosody(raw_suffix)
        core, raw_suffix = cls._split_trailing(cls._spell_percent(core_candidate))
        core, raw_suffix = self._keep_dashed_amount_sign(core, raw_suffix)
        return _CurrencyPhrase(core).speak(), cls._prosody(raw_suffix)

    @staticmethod
    def is_path(core: str) -> bool:
        """Recognize path prefixes on a token without leading wrappers."""
        return _FILE_PATH_RE.match(core) is not None

    @staticmethod
    def _spell_percent(core_candidate: str) -> str:
        """Say a number or range's ``%`` as "percent" and its range dash as "to"."""
        return _NUMERIC_PERCENT_RE.sub(
            lambda amount: re.sub(
                r"(?<=[\d%])[-\u2013](?=[-\u2212]?[\d.])", " to ", amount[0]
            ).replace("%", " percent"),
            core_candidate,
        )

    def _keep_dashed_amount_sign(self, core: str, raw_suffix: str) -> tuple[str, str]:
        """Keep a sign that closes an amount in a dashed token.

        The mover has already taken the signs it can speak out of a dashed token,
        so one still trailing is kept as written: dropping it would leave a bare
        number.
        """
        if EM_DASH in self._token and core[-1:].isdigit() and raw_suffix[:1] in _SIGNS:
            return core + raw_suffix[0], raw_suffix[1:]
        return core, raw_suffix

    @staticmethod
    def _prosody(raw_suffix: str) -> str:
        return "".join(filter(_PROSODY_PUNCTUATION.__contains__, raw_suffix))

    @staticmethod
    def _split_trailing(core_candidate: str) -> tuple[str, str]:
        """Split off trailing symbols, keeping attached marks that affect speech."""
        suffix_start = len(core_candidate)
        for index in range(suffix_start - 1, -1, -1):
            ch = core_candidate[index]
            if ch.isalnum():
                break
            category = unicodedata.category(ch)
            if category not in ("Mn", "Mc") or _VARIATION_SELECTOR_RE.match(ch):
                suffix_start = index
        return core_candidate[:suffix_start], core_candidate[suffix_start:]

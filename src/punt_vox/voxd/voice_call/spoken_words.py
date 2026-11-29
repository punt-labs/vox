"""Words as they are spoken: plain lowercase words, compared as they are."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, final

__all__ = ["SpokenWords"]

# A lone mood tag like "[neutral]": letters and spaces only, and not right after
# a word, so an index such as "items[0]" or "items[x]" is never taken for one.
_MOOD_TAG: Final = re.compile(r"(?<![0-9A-Za-z_\]])\[[A-Za-z][A-Za-z ]{0,30}\]")
_APOSTROPHES: Final = re.compile("['" + chr(0x2018) + chr(0x2019) + chr(0x02BC) + "]")
_NOT_WORD: Final = re.compile(r"[\W_]+")


@final
class SpokenWords:
    """Compare the words the daemon spelled with the words the agent said.

    The daemon spells every digit and symbol of a read-back into words, so no
    number is parsed here and no digit is understood: if the agent says digits
    or symbols where words were spelled, they simply do not match. Both sides
    are lowercase words with punctuation, apostrophes and hyphens folded away.
    """

    __slots__ = ()

    @classmethod
    def said(cls, text: str) -> tuple[str, ...]:
        """Return the words of what the agent said: its mood tags are not speech.

        An agent's reply may carry tags like ``[neutral]`` that are never
        voiced, so they are dropped from this side only.
        """
        return cls._words(_MOOD_TAG.sub(" ", text))

    @classmethod
    def meant(cls, text: str) -> tuple[str, ...]:
        """Return the words the daemon's read-back means the person to hear."""
        return cls._words(text)

    @staticmethod
    def contains(
        said: tuple[str, ...],
        meant: tuple[str, ...],
        then: tuple[str, ...] = (),
    ) -> bool:
        """Return whether ``meant`` appears unbroken in ``said``.

        When ``then`` is given, the match must also end the reply or be followed
        by one of those words: a read-back whose last word can be run on ("twenty"
        into "twenty one") is not heard as written when it is.
        """
        if not meant:
            return False
        width = len(meant)
        return any(
            said[i : i + width] == meant
            and (not then or i + width == len(said) or said[i + width] in then)
            for i in range(len(said) - width + 1)
        )

    @staticmethod
    def _words(text: str) -> tuple[str, ...]:
        plain = _APOSTROPHES.sub("", unicodedata.normalize("NFKC", text).casefold())
        return tuple(_NOT_WORD.sub(" ", plain).split())

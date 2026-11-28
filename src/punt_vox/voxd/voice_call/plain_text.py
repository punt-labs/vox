"""Text that is one plain line: no control character and no line separator."""

from __future__ import annotations

import unicodedata
from typing import Final, Self, final

__all__ = ["PlainText"]

# Control (Cc), line separator (Zl) and paragraph separator (Zp): the characters
# that end a line or move a terminal, whichever way a reader splits text.
_BREAKING: Final = frozenset({"Cc", "Zl", "Zp"})


@final
class PlainText:
    """A string checked to be one line a reader cannot be made to see as two.

    Notes carry the person's words into a block of ``handoff ...`` lines the
    session acts on, so one that holds a line break could print a line that
    looks like an instruction of its own.
    """

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, text: str) -> Self:
        """Wrap *text* for checking."""
        self = super().__new__(cls)
        self._text = text
        return self

    @property
    def is_plain(self) -> bool:
        """Return whether no character of the text breaks a line or controls."""
        return not any(unicodedata.category(c) in _BREAKING for c in self._text)

    def require(self, field: str) -> str:
        """Return the text, or raise naming *field* when it is not plain.

        Raises:
            ValueError: When the text holds a control character or line break.
        """
        if not self.is_plain:
            raise ValueError(
                f"{field} must be one line, with no control or line-break characters"
            )
        return self._text

    def one_line(self) -> str:
        """Return the text with every run of whitespace and control as one space."""
        cleaned = (
            " " if unicodedata.category(c) in _BREAKING else c for c in self._text
        )
        return " ".join("".join(cleaned).split())

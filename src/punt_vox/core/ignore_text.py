"""The text of a git ignore file, and that text with missing rules appended."""

from __future__ import annotations

import re
from typing import Self, final

__all__ = ["IgnoreText"]


@final
class IgnoreText:
    """What a ``.gitignore`` or ``info/exclude`` says, read as its author wrote it.

    Nothing the author wrote is changed.  Rules are only ever appended, in the
    file's own line ending, after finishing a last line left unterminated.
    """

    __slots__ = ("_text",)

    _text: str

    def __new__(cls, text: str) -> Self:
        """Wrap the file's *text*, read without newline translation."""
        self = super().__new__(cls)
        self._text = text
        return self

    def with_rules(self, rules: tuple[str, ...]) -> str:
        """Return the text with every rule it does not list yet appended.

        The text comes back unchanged when it lists them all.  Appended lines
        use the file's first line terminator, and a missing final terminator
        is added first so a rule never fuses onto the author's last rule.
        """
        missing = self._missing(rules)
        if not missing:
            return self._text
        eol = self._eol()
        text = self._text
        if text and not text.endswith("\n"):
            # Finish a trailing CR without writing a second one.
            text += eol.removeprefix(text[-1])
        return f"{text}{eol.join(missing)}{eol}"

    def _missing(self, rules: tuple[str, ...]) -> tuple[str, ...]:
        """Recognize listed rules with either spelling and git's trailing spaces."""
        listed = {
            line.removesuffix("\r").rstrip(" ").removeprefix("/")
            for line in self._text.split("\n")
        }
        return tuple(rule for rule in rules if rule.removeprefix("/") not in listed)

    def _eol(self) -> str:
        """Use CRLF only when the file's first newline uses CRLF."""
        return match[0] if (match := re.search(r"\r?\n", self._text)) else "\n"

"""The text of a git ignore file, and that text with missing rules appended."""

from __future__ import annotations

import re

__all__ = ["with_ignore_rules"]


def with_ignore_rules(text: str, rules: tuple[str, ...]) -> str:
    """Return *text*, an ignore file's own, with every rule it does not list appended.

    *text* is a ``.gitignore`` or ``info/exclude`` read without newline
    translation. Nothing its author wrote is changed, and it comes back as it
    is when it lists every rule. Appended lines use the file's first line
    terminator, and a missing final terminator is added first so a rule never
    fuses onto the author's last rule.
    """
    missing = _missing(text, rules)
    if not missing:
        return text
    eol = _eol(text)
    if text and not text.endswith("\n"):
        # Finish a trailing CR without writing a second one.
        text += eol.removeprefix(text[-1])
    return f"{text}{eol.join(missing)}{eol}"


def _missing(text: str, rules: tuple[str, ...]) -> tuple[str, ...]:
    """Recognize listed rules with either spelling and git's trailing spaces."""
    listed = {
        line.removesuffix("\r").rstrip(" ").removeprefix("/")
        for line in text.split("\n")
    }
    return tuple(rule for rule in rules if rule.removeprefix("/") not in listed)


def _eol(text: str) -> str:
    """Use CRLF only when the file's first newline uses CRLF."""
    return match[0] if (match := re.search(r"\r?\n", text)) else "\n"

"""Decimal TCP port parsing shared by discovery and lifecycle probes."""

from __future__ import annotations

from typing import Self, final

__all__ = ["PortText"]


@final
class PortText:
    """The decimal text representation of a TCP port, as read from a file or env."""

    __slots__ = ("_text",)

    _text: str

    def __new__(cls, text: str) -> Self:
        """Hold *text* unvalidated: :meth:`number` decides whether it is a port."""
        self = super().__new__(cls)
        self._text = text
        return self

    def number(self) -> int:
        """Return the port in 1-65535 the text names, or raise ``ValueError``."""
        preview = f"{self._text[:32]!r}{'...' if len(self._text) > 32 else ''}"
        msg = f"{preview} is not a port (1-65535)"
        if not self._text.isdecimal():
            raise ValueError(msg)
        try:
            port = int(self._text)
        except ValueError:
            raise ValueError(msg) from None
        if not 1 <= port <= 65535:
            raise ValueError(msg)
        return port

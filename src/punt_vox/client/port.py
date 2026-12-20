"""Decimal TCP port parsing shared by discovery and lifecycle probes."""

from __future__ import annotations

import re
from typing import Self, final

__all__ = ["PortText"]


@final
class PortText:
    """A TCP port in 1-65535, parsed from the ASCII decimal text of a file or env."""

    __slots__ = ("_number",)

    # ASCII only: ``str.isdecimal`` accepts any Unicode digit ('١٢٣' is 123),
    # but a port file or ``VOXD_PORT`` is written in ASCII.
    _DIGITS = re.compile(r"[0-9]+")

    _number: int

    def __new__(cls, text: str) -> Self:
        """Parse *text* as a port, or raise ``ValueError`` naming the text."""
        self = super().__new__(cls)
        self._number = cls._parse(text)
        return self

    @property
    def number(self) -> int:
        """Return the port number, already validated to be in 1-65535."""
        return self._number

    @classmethod
    def _parse(cls, text: str) -> int:
        """Return the port *text* names, or raise ``ValueError``."""
        if not cls._DIGITS.fullmatch(text):
            raise cls._refusal(text)
        try:
            port = int(text)
        except ValueError:  # more digits than int() converts
            raise cls._refusal(text) from None
        if not 1 <= port <= 65535:
            raise cls._refusal(text)
        return port

    @staticmethod
    def _refusal(text: str) -> ValueError:
        """Return the error naming *text*, previewing only its first 32 chars."""
        preview = f"{text[:32]!r}{'...' if len(text) > 32 else ''}"
        return ValueError(f"{preview} is not a port (1-65535)")

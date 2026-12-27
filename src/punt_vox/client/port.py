"""Decimal TCP port parsing shared by discovery and lifecycle probes."""

from __future__ import annotations

import re

__all__ = ["parse_port"]

# ASCII only: ``str.isdecimal`` accepts any Unicode digit ('١٢٣' is 123),
# but a port file or ``VOXD_PORT`` is written in ASCII.
_DIGITS = re.compile(r"[0-9]+")


def parse_port(text: str) -> int:
    """Return the TCP port (1-65535) *text* names, or raise ``ValueError``.

    *text* is the ASCII decimal text of a port file or environment variable.
    """
    if not _DIGITS.fullmatch(text):
        raise _refusal(text)
    try:
        port = int(text)
    except ValueError:  # more digits than int() converts
        raise _refusal(text) from None
    if not 1 <= port <= 65535:
        raise _refusal(text)
    return port


def _refusal(text: str) -> ValueError:
    """Return the error naming *text*, previewing only its first 32 chars."""
    preview = f"{text[:32]!r}{'...' if len(text) > 32 else ''}"
    return ValueError(f"{preview} is not a port (1-65535)")

"""Refuse brief text that looks like a credential, naming the kind not the text."""

from __future__ import annotations

import re
from typing import Final, final

__all__ = ["BriefScreen"]

# Each entry: what the match is called in the refusal, and its shape.
_SHAPES: Final = (
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "an API key",
        re.compile(
            r"\b(?:(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"
            r"|gh[pousr]_[A-Za-z0-9]{20,}"
            r"|github_pat_[A-Za-z0-9_]{20,}"
            r"|glpat-[A-Za-z0-9_-]{20,}"
            r"|xox[abprs]-[A-Za-z0-9-]{10,}"
            r"|AKIA[0-9A-Z]{16}"
            r"|AIza[0-9A-Za-z_-]{30,}"
            r"|lin_api_[A-Za-z0-9]{20,})"
        ),
    ),
    ("a bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    (
        "a token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ),
)
# A long unbroken run that mixes letters and digits is a secret, not a name.
_RUN: Final = re.compile(r"[A-Za-z0-9]{32,}")


@final
class BriefScreen:
    """Name the kind of credential a text resembles; it is a backstop, not a promise."""

    __slots__ = ()

    @classmethod
    def kind(cls, text: str) -> str | None:
        """Return what ``text`` looks like, or ``None`` when it looks ordinary."""
        named = next((name for name, shape in _SHAPES if shape.search(text)), None)
        if named is None and any(cls._is_random(run) for run in _RUN.findall(text)):
            return "a long random string"
        return named

    @staticmethod
    def _is_random(run: str) -> bool:
        return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)

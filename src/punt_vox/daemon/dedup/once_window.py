"""One opt-in speech dedup question: was this text played within a window?"""

from __future__ import annotations

import hashlib
import logging
from typing import ClassVar, Self, final

__all__ = ["OnceWindow"]

logger = logging.getLogger(__name__)


@final
class OnceWindow:
    """A speech text and the window, in seconds, its caller dedups within.

    The window is the caller's own: a caller passing ``once=60`` asks about
    the last 60 seconds, whatever window an earlier caller of the same text
    asked about. Identical text in another voice or provider is the same
    question, so the key is the text alone.
    """

    # Hard cap on any window, to bound how long an entry is worth keeping.
    # The ``biff wall`` use case asks for 600 seconds; 3600 is six times that,
    # and a stray ``once=99999999`` cannot pin an entry for longer.
    MAX_TTL_SECONDS: ClassVar[float] = 3600.0

    __slots__ = ("_text", "_ttl_seconds")

    _text: str
    _ttl_seconds: float

    def __new__(cls, text: str, ttl_seconds: float) -> Self:
        """Hold a window of ``ttl_seconds``, clamped to the cap with a warning.

        Raises:
            ValueError: If ``ttl_seconds`` is zero or negative.
        """
        if ttl_seconds <= 0:
            msg = f"ttl_seconds must be positive, got {ttl_seconds}"
            raise ValueError(msg)
        if ttl_seconds > cls.MAX_TTL_SECONDS:
            logger.warning(
                "OnceDedup: ttl_seconds=%.1f exceeds cap %.1f, clamping",
                ttl_seconds,
                cls.MAX_TTL_SECONDS,
            )
            ttl_seconds = cls.MAX_TTL_SECONDS
        self = super().__new__(cls)
        self._text = text
        self._ttl_seconds = ttl_seconds
        return self

    @property
    def ttl_seconds(self) -> float:
        """Return the window in seconds, never above the cap."""
        return self._ttl_seconds

    @property
    def key(self) -> str:
        """Return the dedup key: the md5 of the text alone."""
        return hashlib.md5(self._text.encode(), usedforsecurity=False).hexdigest()

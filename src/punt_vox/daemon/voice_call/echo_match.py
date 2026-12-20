"""How a dropped echo matched the agent's words, without the words."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["EchoMatch"]


@dataclass(frozen=True, slots=True)
class EchoMatch:
    """How a dropped echo matched, without any of the words."""

    heard_words: int
    said_words: int
    score: float  # The share of the compared words that matched in place.
    age_s: float  # Seconds between the agent's text and the echo.

    def wire(self) -> dict[str, object]:
        """Return the match as trace fields."""
        return {
            "heard_words": self.heard_words,
            "said_words": self.said_words,
            "score": round(self.score, 2),
            "age_s": round(self.age_s, 1),
        }

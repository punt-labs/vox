"""What a music provider is asked to generate: a prompt and a length."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["TrackRequest"]


@final
@dataclass(frozen=True, slots=True)
class TrackRequest:
    """One track to generate: the descriptive prompt and the length it should run."""

    prompt: str
    duration_ms: int  # Milliseconds, the unit the provider's API takes.

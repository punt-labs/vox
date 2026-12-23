"""The refusal for speech that needs a voice when no provider is usable."""

from __future__ import annotations

__all__ = ["NoVoiceAvailableError"]


class NoVoiceAvailableError(ValueError):
    """Raised when speech needs a voice and no provider is usable.

    The daemon holds the choice; with no provider holding working credentials
    there is nothing to speak with. The message is the daemon's, naming each
    provider and why it is unusable. A :class:`ValueError` so the wire taxonomy
    answers it as a rejected request, not a daemon fault.
    """

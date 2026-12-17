"""A credential requirement that is never met, worded by the test."""

from __future__ import annotations

from typing import Self, final


@final
class Unmet:
    """Report a fixed sentence as what a provider lacks."""

    __slots__ = ("_message",)

    _message: str

    def __new__(cls, message: str) -> Self:
        """Create the requirement that reports *message*."""
        self = super().__new__(cls)
        self._message = message
        return self

    def unmet_message(self, provider: str) -> str:
        """Return the fixed sentence, whatever the provider."""
        del provider  # The sentence is the test's, not built from the name.
        return self._message

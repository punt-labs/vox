"""The refusal for a Vox config that exists and cannot be read."""

from __future__ import annotations

from typing import Self, final

__all__ = ["ConfigUnreadableError"]


@final
class ConfigUnreadableError(OSError):
    """A Vox config exists but cannot be opened, is not a file, or is unfenced."""

    _summary: str

    def __new__(cls, *args: object) -> Self:
        """Build the error and fix its one-line summary: the file, then why."""
        self = super().__new__(cls, *args)
        self._summary = f"{self.filename}: {self.strerror}"
        return self

    @property
    def summary(self) -> str:
        """Return the one-line refusal: the file, then why."""
        return self._summary

    def __str__(self) -> str:
        """Return the summary, so any handler that prints it names the file."""
        return self._summary

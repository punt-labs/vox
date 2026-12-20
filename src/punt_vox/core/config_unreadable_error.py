"""The refusal for a Vox config that exists and cannot be read."""

from __future__ import annotations

from typing import final

__all__ = ["ConfigUnreadableError"]


@final
class ConfigUnreadableError(OSError):
    """A Vox config exists but cannot be opened, is not a file, or is unfenced."""

    @property
    def summary(self) -> str:
        """Return the one-line refusal: the file, then why."""
        return f"{self.filename}: {self.strerror}"

    def __str__(self) -> str:
        """Return the summary, so any handler that prints it names the file."""
        return self.summary

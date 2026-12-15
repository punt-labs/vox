"""How a command opens the file a CLI option names, without knowing the adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["OptionFiles", "OptionText"]


class OptionText(Protocol):
    """One option's file, ready to read."""

    def text(self) -> str:
        """Return the file's text, or raise a usage error naming the option."""
        ...


class OptionFiles(Protocol):
    """Open the file at *path* for *option*; the CLI passes ``OptionFile``."""

    def __call__(self, path: Path, option: str, /) -> OptionText:
        """Return a reader for *path* whose errors name *option*."""
        ...

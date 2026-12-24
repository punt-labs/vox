"""The repo a client names on the wire: an absolute path, in one spelling."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import final

__all__ = ["RepoRoot"]


@final
@dataclass(frozen=True, slots=True)
class RepoRoot:
    """The absolute root of a client's repo.

    Raises:
        ValueError: If the text is not an absolute path.
    """

    text: str

    def __post_init__(self) -> None:
        if not self.text.startswith("/"):
            msg = f"repo must be an absolute path: {self.text!r}"
            raise ValueError(msg)

    @property
    def normalized(self) -> str:
        """Return the root with no trailing slash and no ``.`` segments."""
        # normpath keeps a leading "//" as is, so the slashes are collapsed first.
        return posixpath.normpath(f"/{self.text.lstrip('/')}")

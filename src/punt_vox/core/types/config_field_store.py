"""What the worker policy may ask of the repository's config store."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ConfigFieldStore"]


class ConfigFieldStore(Protocol):
    """Read and rewrite single config fields, apart from which class stores them.

    :class:`~punt_vox.core.config.ConfigStore` is the one implementation;
    callers that only read or rewrite a named field depend on this view.
    """

    def read_field(self, field: str, *, strict: bool = False) -> str | None:
        """Return the value of *field*, or ``None`` when no layer sets it."""
        ...

    def update_field(
        self,
        key: str,
        transform: Callable[[str | None], str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> str:
        """Replace *key* with ``transform(current)`` under the file's lock."""
        ...

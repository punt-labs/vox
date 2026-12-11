"""Which ``vox.md`` the durable fields of one config directory are read from."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.frontmatter import Frontmatter

__all__ = ["TrackedConfig"]


@final
class TrackedConfig:
    """A directory's own ``vox.md``, or the global one while it has none.

    A repo that holds only ``vox.local.md`` (the first local write creates it)
    must not lose the provider the user set globally, so durable fields read
    from the global file until the directory has a ``vox.md`` of its own.
    """

    __slots__ = ("_inherited", "_own")

    _own: Frontmatter
    _inherited: Frontmatter

    def __new__(cls, own: Frontmatter, inherited: Frontmatter) -> Self:
        """Pair a directory's ``vox.md`` with the global one it falls back to."""
        self = super().__new__(cls)
        self._own = own
        self._inherited = inherited
        return self

    @property
    def own(self) -> Frontmatter:
        """Return this directory's own ``vox.md``: the file writes go to."""
        return self._own

    def source(self) -> Frontmatter:
        """Return the file the durable fields are read from now."""
        return self._own if self._own.path.exists() else self._inherited

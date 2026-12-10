"""The list of files vox ships into its ``.punt-labs/[local/]vox/`` subtree."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Self, final

__all__ = ["VendoredInventory"]


@final
@dataclass(frozen=True, slots=True)
class VendoredInventory:
    """A sorted set of file names, each directly inside the vendored subtree.

    The inventory is vox's record of what it owns there, so a refresh can
    replace and prune exactly those files (PLD-9, TED-11). It always lists
    itself. Configuration, local data and markers are never vendored, so
    :meth:`dropped_from` never names them, whatever an inventory claims.
    """

    names: tuple[str, ...]

    FILE_NAME: ClassVar[str] = ".vendored-manifest"
    GUIDE_NAME: ClassVar[str] = "CLAUDE.md"
    _NEVER_VENDORED: ClassVar[frozenset[str]] = frozenset(
        {"vox.md", "vox.local.md", "enabled", "opt-out", "disabled", "call", "local"}
    )

    @classmethod
    def shipped(cls) -> Self:
        """Return the inventory this vox version deposits."""
        return cls(tuple(sorted((cls.FILE_NAME, cls.GUIDE_NAME))))

    @classmethod
    def parse(cls, text: str, source: str) -> Self:
        """Return the inventory *text* holds, read from *source*.

        Raises:
            ValueError: A line names anything but a plain file name, such as a
                path with a separator or ``..`` that would reach outside the
                subtree.
        """
        names = {line for line in text.splitlines() if line}
        for name in sorted(names):
            if name in {".", ".."} or "/" in name or "\\" in name:
                msg = (
                    f"{source!r} lists {name!r}, which is not a file name in "
                    "the vox subtree; refusing to use it"
                )
                raise ValueError(msg)
        return cls(tuple(sorted(names)))

    def text(self) -> str:
        """Return the inventory as written to disk: one name per line."""
        return "".join(f"{name}\n" for name in self.names)

    def __contains__(self, name: object) -> bool:
        """Return whether *name* is listed."""
        return name in self.names

    def dropped_from(self, current: VendoredInventory) -> tuple[str, ...]:
        """Return the names this lists and *current* does not, safe to prune."""
        return tuple(
            name
            for name in self.names
            if name not in current and name not in self._NEVER_VENDORED
        )

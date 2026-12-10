"""The list of files vox ships into its ``.punt-labs/[local/]vox/`` subtree."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import ClassVar, Self, final

__all__ = ["VendoredInventory"]


@final
@dataclass(frozen=True, slots=True)
class VendoredInventory:
    """A sorted set of file names, each directly inside the vendored subtree.

    The inventory is vox's record of what it owns there, so a refresh can
    replace and prune exactly those files (PLD-9, TED-11). It always lists
    itself. Configuration, local data and markers are never vendored.

    Names are compared as the filesystem may: macOS treats ``VOX.md`` and
    ``vox.md`` as one file, and a composed and a decomposed accent as one
    name. Every comparison therefore uses :meth:`_key` -- NFC, casefolded,
    NFC again -- so no spelling of vox's own state can be pruned.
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
                subtree, or a name that is, in any case or normal form, one of
                vox's configuration files, markers or data directories.
        """
        names = {line for line in text.splitlines() if line}
        for name in sorted(names):
            cls._refuse_entry(name, source)
        return cls(tuple(sorted(names)))

    def text(self) -> str:
        """Return the inventory as written to disk: one name per line."""
        return "".join(f"{name}\n" for name in self.names)

    def __contains__(self, name: object) -> bool:
        """Return whether *name* is listed, in any case or normal form."""
        return isinstance(name, str) and self._key(name) in self._keys()

    def dropped_from(self, current: VendoredInventory) -> tuple[str, ...]:
        """Return the names this lists and *current* does not, safe to prune.

        Never returns the inventory itself or vox's own state, whatever its
        spelling, nor a name that only differs from a current one in case or
        normal form -- on macOS that is the current file.
        """
        keep = current._keys() | self._protected() | {self._key(self.FILE_NAME)}
        return tuple(name for name in self.names if self._key(name) not in keep)

    @classmethod
    def _refuse_entry(cls, name: str, source: str) -> None:
        """Raise ``ValueError`` unless *name* is a file the inventory may own."""
        if name in {".", ".."} or "/" in name or "\\" in name:
            msg = (
                f"{source!r} lists {name!r}, which is not a file name in "
                "the vox subtree; refusing to use it"
            )
            raise ValueError(msg)
        if cls._key(name) in cls._protected():
            msg = (
                f"{source!r} lists {name!r}, which is vox's own state, never a "
                "vendored file; refusing to use it"
            )
            raise ValueError(msg)

    def _keys(self) -> frozenset[str]:
        """Return the comparison key of every listed name."""
        return frozenset(map(self._key, self.names))

    @classmethod
    def _protected(cls) -> frozenset[str]:
        """Return the comparison keys of the names vox never vendors."""
        return frozenset(map(cls._key, cls._NEVER_VENDORED))

    @staticmethod
    def _key(name: str) -> str:
        """Return *name* as a case- and normalization-insensitive filesystem would."""
        return unicodedata.normalize(
            "NFC", unicodedata.normalize("NFC", name).casefold()
        )

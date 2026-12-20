"""The list of files vox ships into its ``.punt-labs/[local/]vox/`` subtree."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Self, final

from punt_vox.core.folded_name import FoldedName
from punt_vox.setup.vendored_collision import VendoredInventoryError

__all__ = ["VendoredInventory"]


@final
@dataclass(frozen=True, slots=True)
class VendoredInventory:
    """A sorted set of file names, each directly inside the vendored subtree.

    The inventory is vox's record of what it owns there, so a refresh can
    replace and prune exactly those files (PLD-9, TED-11). It always lists
    itself. Configuration, local data and markers are never vendored.

    Ownership is by exact name: on a case-sensitive disk ``claude.md`` and
    ``CLAUDE.md`` are two files, and listing one never claims the other. The
    refusal of vox's own state is wider, since macOS treats ``VOX.md`` and
    ``vox.md`` as one file and a composed and a decomposed accent as one
    name: those checks use :meth:`_key` -- NFC, casefolded, NFC again -- so no
    spelling of vox's own state can be listed or pruned.
    """

    names: tuple[str, ...]

    FILE_NAME: ClassVar[str] = ".vendored-manifest"
    GUIDE_NAME: ClassVar[str] = "CLAUDE.md"
    _NEVER_VENDORED: ClassVar[frozenset[str]] = frozenset(
        {"vox.md", "vox.local.md", "enabled", "opt-out", "disabled", "call", "local"}
    )
    # Every lock vox takes beside a file it writes ends in ``.lock``
    # (``gitignore.lock``, ``.vox.md.lock``); none is ever vendored.
    _LOCK_SUFFIX: ClassVar[str] = ".lock"
    # Punt Labs keeps personal data under names ending in ``.local`` or holding
    # ``.local.`` (PLD-4, punt-kit ``audit_layout``); the bare ``local`` zone is
    # in _NEVER_VENDORED.  ``locales.md`` matches neither and stays vendorable.
    _LOCAL_MARK: ClassVar[str] = ".local"
    # The longest file name APFS, ext4 and most other filesystems accept.
    _MAX_NAME_BYTES: ClassVar[int] = 255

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
                subtree, a name longer than 255 bytes, a lock file, or a name
                that is, in any case or normal form, one of vox's
                configuration files, markers or data directories, or a
                personal file by the local convention (``config.local.yaml``).
        """
        names = {line for line in text.splitlines() if line}
        for name in sorted(names):
            cls._refuse_entry(name, source)
        return cls(tuple(sorted(names)))

    def text(self) -> str:
        """Return the inventory as written to disk: one name per line."""
        return "".join(f"{name}\n" for name in self.names)

    def __contains__(self, name: object) -> bool:
        """Return whether exactly *name* is listed."""
        return name in self.names

    def with_name(self, name: str) -> Self:
        """Return this inventory with *name* listed as well."""
        return type(self)(tuple(sorted({*self.names, name})))

    def union(self, other: VendoredInventory) -> Self:
        """Return an inventory listing every name either one lists."""
        return type(self)(tuple(sorted({*self.names, *other.names})))

    @classmethod
    def same_name(cls, left: str, right: str) -> bool:
        """Return whether a disk that ignores case and normal form sees one name."""
        return cls._key(left) == cls._key(right)

    def dropped_from(self, current: VendoredInventory) -> tuple[str, ...]:
        """Return the names this lists and *current* does not, to prune.

        Never returns the inventory itself, vox's own state or a lock, whatever
        the spelling. A name differing from a current one only in case or
        normal form is returned: on a case-sensitive disk it is another file.
        Where it is the same file, the caller must keep it.
        """
        return tuple(
            name
            for name in self.names
            if name not in current and not self._never_pruned(name)
        )

    @classmethod
    def _refuse_entry(cls, name: str, source: str) -> None:
        """Raise :class:`VendoredInventoryError` unless *name* may be owned."""
        reason = next((why for broken, why in cls._faults(name) if broken), "")
        if reason:
            msg = f"{source!r} lists {reason}; refusing to use it"
            raise VendoredInventoryError(msg)

    @classmethod
    def _faults(cls, name: str) -> tuple[tuple[bool, str], ...]:
        """Return each way *name* may fail to be ownable, and how to say so."""
        return (
            (
                name in {".", ".."} or bool({"/", "\\"}.intersection(name)),
                f"{name!r}, which is not a file name in the vox subtree",
            ),
            (
                len(name.encode("utf-8")) > cls._MAX_NAME_BYTES,
                f"a name longer than {cls._MAX_NAME_BYTES} bytes ({name[:40]!r}...)",
            ),
            (
                cls._is_lock(name),
                f"{name!r}, a lock file vox takes while writing, not vendored",
            ),
            (
                cls._key(name) in cls._protected(),
                f"{name!r}, which is vox's own state, never a vendored file",
            ),
            (
                cls._is_local(name),
                f"{name!r}, personal data by the local convention, never vendored",
            ),
        )

    @classmethod
    def _protected(cls) -> frozenset[str]:
        """Return the comparison keys of the names vox never vendors."""
        return frozenset(map(cls._key, cls._NEVER_VENDORED))

    @classmethod
    def _never_pruned(cls, name: str) -> bool:
        """Return whether *name*, in any spelling, is the inventory, state, or private.

        Private means a lock or a local-convention name.
        """
        key = cls._key(name)
        owned = cls._protected() | {cls._key(cls.FILE_NAME)}
        return key in owned or cls._is_lock(name) or cls._is_local(name)

    @classmethod
    def _is_lock(cls, name: str) -> bool:
        """Return whether *name* is, in any case or normal form, a lock file."""
        return cls._key(name).endswith(cls._LOCK_SUFFIX)

    @classmethod
    def _is_local(cls, name: str) -> bool:
        """Return whether *name*, in any spelling, is a local-convention name."""
        key = cls._key(name)
        return key.endswith(cls._LOCAL_MARK) or f"{cls._LOCAL_MARK}." in key

    @staticmethod
    def _key(name: str) -> str:
        """Return *name* as a case- and normalization-insensitive filesystem would."""
        return FoldedName(name).text

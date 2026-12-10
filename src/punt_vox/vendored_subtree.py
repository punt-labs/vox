"""Deposit vox's vendored files and the inventory that proves vox owns them.

:class:`VendoredSubtree` reads the inventory a previous ``enable`` left in
``.punt-labs/[local/]vox/`` and plans the next deposit without writing anything,
so a refusal changes no file; :class:`VendoredDeposit` is that plan, applied
once every other check of ``enable`` has passed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.seed_notices import SeedNotices
from punt_vox.tool_owned_file import ToolOwnedFile
from punt_vox.vendored_inventory import VendoredInventory

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.deposited_files import DepositedGuide

__all__ = ["VendoredDeposit", "VendoredSubtree"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class VendoredDeposit:
    """One planned deposit: the guide, the inventory, and what to prune."""

    guide: DepositedGuide
    inventory: ToolOwnedFile
    prune: tuple[ToolOwnedFile, ...]
    replaced: tuple[Path, ...]
    refresh: bool
    bootstrap: bool

    @property
    def paths(self) -> tuple[Path, ...]:
        """Return every path the deposit may write or remove."""
        return (
            self.guide.path,
            self.inventory.path,
            *(owned.path for owned in self.prune),
        )

    def apply(self) -> None:
        """Write the guide and inventory, then remove what is no longer shipped.

        Rewriting identical bytes is skipped (TED-12), so a second ``enable``
        changes nothing.
        """
        for path in self.replaced:
            notice = f"replacing {path}, which differs from the shipped copy"
            logger.warning("%s", notice)
            SeedNotices.report(notice)
        self.guide.deposit(refresh=self.refresh)
        if self.refresh or self.bootstrap:
            self.inventory.write(VendoredInventory.shipped().text())
        for owned in self.prune:
            owned.remove()


@final
class VendoredSubtree:
    """The vendored files of one scope's ``.punt-labs/[local/]vox/`` directory."""

    __slots__ = ("_guide", "_guide_file", "_inventory")

    _guide: DepositedGuide
    _guide_file: ToolOwnedFile
    _inventory: ToolOwnedFile

    def __new__(cls, guide: DepositedGuide, guide_file: ToolOwnedFile) -> Self:
        """Bind the subtree that holds *guide*, whose file is *guide_file*."""
        self = super().__new__(cls)
        self._guide = guide
        self._guide_file = guide_file
        self._inventory = guide_file.sibling(VendoredInventory.FILE_NAME)
        return self

    @property
    def guide_path(self) -> Path:
        """Return the deposited guide path."""
        return self._guide.path

    @property
    def inventory_path(self) -> Path:
        """Return the inventory path."""
        return self._inventory.path

    def plan(self, *, refresh: bool) -> VendoredDeposit:
        """Return the deposit ``enable`` would make, writing nothing.

        With no previous inventory the shipped one stands in for it, and a
        refresh replaces each differing file, naming it (PLD-9 bootstrap).

        Raises:
            ValueError: The subtree, inventory or guide is reached through a
                symlink, the inventory or guide exists and is not a regular
                file (a directory, a FIFO), the inventory names something
                other than a file in the subtree or names vox's own state, a
                path to prune is a symlink, or a path vox ships is occupied
                but the inventory does not list it -- a collision, since vox
                cannot prove the file is its own.
            OSError: The inventory or the packaged guide cannot be read.
        """
        self._refuse_unwritable()
        shipped = VendoredInventory.shipped()
        bootstrap = not self._inventory.is_present()
        previous = shipped if bootstrap else self._previous()
        self._refuse_collision(previous, shipped)
        replaced = (
            (self._guide.path,)
            if bootstrap and refresh and self._guide.differs()
            else ()
        )
        prune = self._prunable(previous.dropped_from(shipped)) if refresh else ()
        return VendoredDeposit(
            guide=self._guide,
            inventory=self._inventory,
            prune=prune,
            replaced=replaced,
            refresh=refresh,
            bootstrap=bootstrap,
        )

    def _previous(self) -> VendoredInventory:
        """Return the inventory a previous ``enable`` left."""
        path = self._inventory.path
        return VendoredInventory.parse(path.read_text(encoding="utf-8"), str(path))

    def _refuse_collision(
        self, previous: VendoredInventory, shipped: VendoredInventory
    ) -> None:
        """Raise ``ValueError`` for a shipped path that is occupied but not listed."""
        for name in shipped.names:
            path = self._guide_file.sibling(name).path
            occupied = path.exists() or path.is_symlink()
            if name == VendoredInventory.FILE_NAME or name in previous or not occupied:
                continue
            msg = (
                f"collision: {path} exists but {self._inventory.path} does not "
                "list it, so vox cannot tell it is its own; move it aside and "
                "run enable again"
            )
            raise ValueError(msg)

    def _refuse_unwritable(self) -> None:
        """Raise ``ValueError`` unless the inventory and guide can be written."""
        for owned in (self._inventory, self._guide_file):
            owned.refuse_symlinks()
            self._refuse_irregular(owned.path)

    @staticmethod
    def _refuse_irregular(path: Path) -> None:
        """Raise ``ValueError`` when *path* exists and is not a regular file.

        A directory there reads as absent, so enable would bootstrap and fail
        only at the final write, after other files had changed; a FIFO would
        block the write's open forever.
        """
        if path.exists() and not path.is_file():
            msg = (
                f"{str(path)!r} exists and is not a regular file; refusing to write it"
            )
            raise ValueError(msg)

    def _prunable(self, names: tuple[str, ...]) -> tuple[ToolOwnedFile, ...]:
        """Return the regular files among *names*; refuse a symlink at any of them.

        A link at a prune path is never vox's own deposit, and on a
        case-insensitive disk it may stand for a file vox must keep, so the
        refresh stops rather than remove it. A directory is not a vendored
        file and is left alone.

        Raises:
            ValueError: A name is a symlink, or one sits between the repo
                root and it.
        """
        owned = tuple(map(self._guide_file.sibling, names))
        for candidate in owned:
            candidate.refuse_symlinks()
        return tuple(candidate for candidate in owned if candidate.path.is_file())

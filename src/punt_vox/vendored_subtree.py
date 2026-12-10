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
    """One planned deposit: the guide, what to prune, and the inventory to write.

    ``listing`` is the inventory the deposit leaves; ``relist`` says whether it
    must be written, so a plain ``enable`` with nothing to add leaves the file
    untouched. ``notices`` are the warnings to give before anything changes.
    """

    guide: DepositedGuide
    inventory: ToolOwnedFile
    listing: VendoredInventory
    relist: bool
    prune: tuple[ToolOwnedFile, ...]
    notices: tuple[str, ...]
    refresh: bool

    @property
    def paths(self) -> tuple[Path, ...]:
        """Return every path the deposit may write or remove."""
        return (
            self.guide.path,
            self.inventory.path,
            *(owned.path for owned in self.prune),
        )

    def apply(self) -> None:
        """Write the guide, remove what is no longer shipped, then the inventory.

        The inventory is written last, so a removal that fails leaves the old
        one, still listing the file, and the next refresh removes it. Rewriting
        identical bytes is skipped (TED-12), so a second ``enable`` changes
        nothing.
        """
        for notice in self.notices:
            logger.warning("%s", notice)
            SeedNotices.report(notice)
        self.guide.deposit(refresh=self.refresh)
        for owned in self.prune:
            owned.remove()
        if self.relist:
            self.inventory.write(self.listing.text())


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

    def plan(self, *, refresh: bool) -> VendoredDeposit:
        """Return the deposit ``enable`` would make, writing nothing.

        With no previous inventory the shipped one stands in for it, and each
        differing file is named: a refresh replaces it, and a plain ``enable``
        keeps it and says a refresh will (PLD-9 bootstrap). Every file the
        deposit writes is listed in the inventory it writes.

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
        listing = self._listing(previous, shipped, refresh=refresh)
        return VendoredDeposit(
            guide=self._guide,
            inventory=self._inventory,
            listing=listing,
            relist=bootstrap or refresh or listing != previous,
            prune=self._prunable(previous, shipped) if refresh else (),
            notices=self._notices(refresh=refresh) if bootstrap else (),
            refresh=refresh,
        )

    def _listing(
        self,
        previous: VendoredInventory,
        shipped: VendoredInventory,
        *,
        refresh: bool,
    ) -> VendoredInventory:
        """Return the inventory to leave: the shipped one on a refresh.

        A plain ``enable`` keeps what the previous inventory listed, a retired
        name included so the next refresh still removes it, and adds the guide
        when it writes one the previous inventory did not list.
        """
        if refresh:
            return shipped
        if self._guide.is_present():
            return previous
        return previous.with_name(VendoredInventory.GUIDE_NAME)

    def _notices(self, *, refresh: bool) -> tuple[str, ...]:
        """Return the warning naming a differing guide on the first deposit."""
        if not self._guide.differs():
            return ()
        path = self._guide.path
        if refresh:
            return (f"replacing {path}, which differs from the shipped copy",)
        return (
            (
                f"{path} differs from the shipped copy; "
                "`vox enable --refresh` will replace it"
            ),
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

    def _prunable(
        self, previous: VendoredInventory, shipped: VendoredInventory
    ) -> tuple[ToolOwnedFile, ...]:
        """Return the regular files *previous* lists and *shipped* does not.

        A link at a prune path is never vox's own deposit, and on a
        case-insensitive disk it may stand for a file vox must keep, so the
        refresh stops rather than remove it. A directory is not a vendored
        file and is left alone. A name that is the same file as one vox ships
        -- ``claude.md`` on a disk that ignores case -- is kept.

        Raises:
            ValueError: A name is a symlink, or one sits between the repo
                root and it.
        """
        owned = tuple(map(self._guide_file.sibling, previous.dropped_from(shipped)))
        for candidate in owned:
            candidate.refuse_symlinks()
        kept = self._existing(shipped)
        return tuple(
            candidate
            for candidate in owned
            if self._is_separate_file(candidate.path, kept)
        )

    def _existing(self, inventory: VendoredInventory) -> tuple[Path, ...]:
        """Return the paths of the regular files *inventory* lists here."""
        paths = (self._guide_file.sibling(name).path for name in inventory.names)
        return tuple(path for path in paths if path.is_file())

    @staticmethod
    def _is_separate_file(path: Path, kept: tuple[Path, ...]) -> bool:
        """Return whether *path* is a regular file and none of *kept*."""
        return path.is_file() and not any(path.samefile(other) for other in kept)

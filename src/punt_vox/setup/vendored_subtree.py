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

from punt_vox.core.folded_name import FoldedName
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.setup.tool_owned_file import ToolOwnedFile
from punt_vox.setup.vendored_collision import (
    VendoredCollisionError,
    VendoredInventoryError,
)
from punt_vox.setup.vendored_inventory import VendoredInventory

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.setup.deposited_files import DepositedGuide

__all__ = ["VendoredDeposit", "VendoredSubtree"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class VendoredDeposit:
    """One planned deposit: the guide, what to prune, and the inventory to write.

    ``previous`` is the inventory on disk (the shipped one when there is
    none, ``bootstrap``); ``listing`` is the one the deposit leaves. A plain
    ``enable`` with nothing to add leaves the file untouched. ``notices`` are
    the warnings to give before anything changes.
    """

    guide: DepositedGuide
    inventory: ToolOwnedFile
    previous: VendoredInventory
    listing: VendoredInventory
    prune: tuple[ToolOwnedFile, ...]
    notices: tuple[str, ...]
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
        """Write the guide, remove what is no longer shipped, then the inventory.

        The inventory on disk always covers every file vox has written: before
        the guide is written it lists the old names and the new ones, and only
        after every removal does it shrink to the final listing. A failure at
        any step therefore leaves an inventory the next ``enable`` accepts, and
        a removal that failed is still listed for the next refresh. Rewriting
        identical bytes is skipped (TED-12), so a second ``enable`` changes
        nothing.
        """
        for notice in self.notices:
            self._report(notice)
        self._publish(self.listing.union(self.previous))
        self.guide.deposit(refresh=self.refresh)
        for owned in self.prune:
            owned.remove()
            self._report(f"removed {owned.path}, no longer shipped")
        self._publish(self.listing)

    def _publish(self, listing: VendoredInventory) -> None:
        """Write *listing* unless a plain ``enable`` has nothing to change."""
        if self.bootstrap or self.refresh or listing != self.previous:
            self.inventory.write(listing.text())

    @staticmethod
    def _report(notice: str) -> None:
        """Give *notice* to the log and to the caller's reply."""
        logger.warning("%s", notice)
        SeedNotices.report(notice)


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
        dropped = self._dropped(previous, shipped) if refresh else ()
        notices = self._notices(refresh=refresh) if bootstrap else ()
        return VendoredDeposit(
            guide=self._guide,
            inventory=self._inventory,
            previous=previous,
            listing=self._listing(previous, shipped, refresh=refresh),
            prune=tuple(owned for owned in dropped if owned.path.is_file()),
            notices=notices + self._left_alone(dropped),
            refresh=refresh,
            bootstrap=bootstrap,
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
        when it writes one the previous inventory did not list. The inventory
        always lists itself.
        """
        if refresh:
            return shipped
        listing = previous.with_name(VendoredInventory.FILE_NAME)
        if self._guide.is_present():
            return listing
        return listing.with_name(VendoredInventory.GUIDE_NAME)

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
        """Return the inventory a previous ``enable`` left.

        Raises:
            ValueError: The inventory is not UTF-8, or lists a name it may not.
        """
        path = self._inventory.path
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            msg = f"{path} is not valid UTF-8; move it aside and run enable again"
            raise VendoredInventoryError(msg) from exc
        return VendoredInventory.parse(text, str(path))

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
            raise VendoredCollisionError(msg)

    def _refuse_unwritable(self) -> None:
        """Raise ``ValueError`` unless the inventory and guide can be written."""
        for owned in (self._inventory, self._guide_file):
            owned.refuse_unwritable()

    def _dropped(
        self, previous: VendoredInventory, shipped: VendoredInventory
    ) -> tuple[ToolOwnedFile, ...]:
        """Return what *previous* lists and *shipped* does not, that is not shipped.

        A link at such a path is never vox's own deposit, and on a
        case-insensitive disk it may stand for a file vox must keep, so the
        refresh stops rather than remove it. A name the disk opens as a shipped
        file without an entry of its own -- ``claude.md`` beside ``CLAUDE.md``
        on a disk that ignores case -- is the shipped file and is kept. A hard
        link with an entry of its own, whatever its spelling, is a separate
        retired name and is removed.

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
            if not any(self._is_alias(candidate.path, other) for other in kept)
        )

    def _existing(self, inventory: VendoredInventory) -> tuple[Path, ...]:
        """Return the paths of the regular files *inventory* lists here."""
        paths = (self._guide_file.sibling(name).path for name in inventory.names)
        return tuple(path for path in paths if path.is_file())

    @staticmethod
    def _is_alias(path: Path, shipped: Path) -> bool:
        """Return whether *path* is *shipped* under a spelling the disk equates.

        Equal folded names and one inode are not enough: on a disk that keeps
        case, ``claude.md`` hard-linked to ``CLAUDE.md`` is a second entry, a
        retired name to remove.  The two are one file only when the directory
        does not list both spellings as entries of their own; a disk that
        ignores case lists one, under whichever spelling it was stored.
        """
        if not (
            path.exists()
            and FoldedName(path.name) == FoldedName(shipped.name)
            and path.samefile(shipped)
        ):
            return False
        listed = {entry.name for entry in path.parent.iterdir()}
        return not {path.name, shipped.name} <= listed

    @staticmethod
    def _left_alone(dropped: tuple[ToolOwnedFile, ...]) -> tuple[str, ...]:
        """Return a notice for each dropped name that is a directory."""
        return tuple(
            f"{owned.path} is a directory; left alone and dropped from the inventory"
            for owned in dropped
            if owned.path.is_dir()
        )

"""Why ``vox enable --refresh`` would refuse, as a reason that names no path."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, unique
from typing import Self

from punt_vox.setup.vendored_collision import (
    VendoredCollisionError,
    VendoredInventoryError,
)

__all__ = ["BlockerReason", "RefreshBlocker"]


@unique
class BlockerReason(Enum):
    """The step of a refresh that refuses, worded for a diagnostic row."""

    OPTED_OUT = (
        "vox is opted out here; run 'vox enable --scope project --clear-opt-out' first"
    )
    MANAGED_IN_PROJECT = (
        "no command refreshes a personal file while project scope is enabled; "
        "to drop the personal scope delete .punt-labs/local/vox/enabled and its "
        "import line in CLAUDE.local.md by hand"
    )
    LINKED_PATH = "a symlink stands in the path of a file vox writes; remove it"
    UNWRITABLE_MARKER = (
        "a file vox writes is a link or not a regular file; move or remove it"
    )
    HOST_LINK = "the host file is a link a refresh will not write through; replace it"
    NOT_OWNED = "a vendored file is not owned by vox; move or remove it"
    GUIDE_PATH = (
        "the guide, its inventory or their directory is a link or not a "
        "regular file; move or remove it"
    )
    INVENTORY = (
        "the vendored inventory cannot be read or lists a name vox may not own; "
        "fix or remove it"
    )
    HOST_UNREADABLE = "the host file cannot be read; fix its permissions or encoding"
    HOST_FENCE = "the host file ends inside an unclosed code fence; close it"
    SETTINGS = "the settings file cannot take vox's grants; fix or remove it"
    PERSONAL_TARGET = (
        "a personal path is tracked or not git-ignored, or git cannot be asked"
    )
    UNREACHABLE = "a path a refresh writes cannot be examined"


@dataclass(frozen=True, slots=True)
class RefreshBlocker:
    """What stops a refresh: a reason, and the OS cause where there is one.

    *contained* is whether the host file was shown to stay inside the repository.
    Where it is not, nothing may read the host.
    """

    reason: BlockerReason
    cause: str = ""
    contained: bool = True

    @classmethod
    def raised(
        cls,
        reason: BlockerReason,
        exc: ValueError | OSError,
        *,
        contained: bool = True,
    ) -> Self:
        """Return the blocker for *exc*, raised while *reason*'s step ran.

        An ``OSError`` is reported by its ``strerror`` and never by its message,
        which carries a path.
        """
        if isinstance(exc, UnicodeDecodeError):
            return cls(reason, "not valid utf-8", contained)
        if isinstance(exc, OSError):
            cause = (exc.strerror or "").lower()
            keeps = reason is BlockerReason.HOST_UNREADABLE
            return cls(reason if keeps else BlockerReason.UNREACHABLE, cause, contained)
        if isinstance(exc, VendoredCollisionError):
            return cls(BlockerReason.NOT_OWNED, contained=contained)
        if isinstance(exc, VendoredInventoryError):
            return cls(BlockerReason.INVENTORY, contained=contained)
        if reason is BlockerReason.HOST_UNREADABLE:
            return cls(BlockerReason.HOST_FENCE, contained=contained)
        return cls(reason, contained=contained)

    def __str__(self) -> str:
        """Return the reason, with its cause in parentheses where there is one."""
        if self.cause:
            return f"{self.reason.value} ({self.cause})"
        return self.reason.value

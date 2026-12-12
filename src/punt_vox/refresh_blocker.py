"""Why ``vox enable --refresh`` would refuse, as a reason that names no path."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, unique
from typing import Self

from punt_vox.vendored_collision import VendoredCollisionError

__all__ = ["BlockerReason", "RefreshBlocker"]


@unique
class BlockerReason(Enum):
    """The step of a refresh that refuses, worded for a diagnostic row."""

    OPTED_OUT = (
        "vox is opted out here; run 'vox enable --scope project --clear-opt-out' first"
    )
    MANAGED_IN_PROJECT = (
        "no command refreshes a personal file while project scope is enabled; "
        "run 'vox disable --scope local' to drop the personal scope"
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
    HOST_UNREADABLE = "the host file cannot be read; fix its permissions or encoding"
    HOST_FENCE = "the host file ends inside an unclosed code fence; close it"
    SETTINGS = "the settings file cannot take vox's grants; fix or remove it"
    PERSONAL_TARGET = (
        "a personal path is tracked or not git-ignored, or git cannot be asked"
    )
    UNREACHABLE = "a path a refresh writes cannot be examined"


@dataclass(frozen=True, slots=True)
class RefreshBlocker:
    """What stops a refresh: a reason, and the OS cause where there is one."""

    reason: BlockerReason
    cause: str = ""

    @classmethod
    def raised(cls, reason: BlockerReason, exc: ValueError | OSError) -> Self:
        """Return the blocker for *exc*, raised while *reason*'s step ran.

        An ``OSError`` is reported by its ``strerror`` and never by its message,
        which carries a path.
        """
        if isinstance(exc, UnicodeDecodeError):
            return cls(reason, "not valid utf-8")
        if isinstance(exc, OSError):
            cause = (exc.strerror or "").lower()
            keeps = reason is BlockerReason.HOST_UNREADABLE
            return cls(reason if keeps else BlockerReason.UNREACHABLE, cause)
        if isinstance(exc, VendoredCollisionError):
            return cls(BlockerReason.NOT_OWNED)
        if reason is BlockerReason.HOST_UNREADABLE:
            return cls(BlockerReason.HOST_FENCE)
        return cls(reason)

    def __str__(self) -> str:
        """Return the reason, with its cause in parentheses where there is one."""
        if self.cause:
            return f"{self.reason.value} ({self.cause})"
        return self.reason.value

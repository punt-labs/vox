"""What the file a host write lands on must not be."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["NO_RULE", "HostRule"]


@dataclass(frozen=True, slots=True)
class HostRule:
    """The directories and files vox owns, and the check a destination must pass.

    A host that is a link lands on the file it names. That file may not lie in
    one of *directories* or be one of *files* (vox writes those itself), and
    *verify*, when given, must accept it: in personal scope it refuses a file
    git tracks or does not ignore. The rule is applied to the destination
    decided under the lock, not only to the one seen before it.
    """

    directories: tuple[Path, ...] = ()
    files: tuple[Path, ...] = ()
    # None means the scope has no further check; the shared scope has none.
    verify: Callable[[Path], None] | None = None
    # Files only known by asking git (the exclude file); asked when the rule is
    # applied, so building the rule runs no git. None means there are none.
    asked_files: Callable[[], tuple[Path, ...]] | None = None

    def owned_files(self) -> tuple[Path, ...]:
        """Return every file vox owns, asking git again on each call.

        A file staged while a lock was awaited is then among them.
        """
        if self.asked_files is None:
            return self.files
        return (*self.files, *self.asked_files())


# The rule that adds no check; frozen, so one instance serves every writer.
NO_RULE = HostRule()

"""Distinguish live Darwin process groups from zombie-only groups."""

from __future__ import annotations

import subprocess
from typing import Self, final


@final
class DarwinProcessTable:
    """One process group, judged only from complete, successful Darwin listings."""

    __slots__ = ("_group",)
    _group: int

    def __new__(cls, group: int) -> Self:
        """Bind the process group whose members the listing is searched for."""
        self = super().__new__(cls)
        self._group = group
        return self

    def has_live_members(self, timeout: float) -> bool:
        """Check for a non-zombie member of the group without sending a signal."""
        scan = subprocess.run(
            ["/bin/ps", "-ax", "-o", "pgid=,stat="],
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        rows = scan.stdout.strip().splitlines()
        if scan.stderr or not rows:
            raise RuntimeError(
                "Cannot verify worker process group: incomplete ps output"
            )
        expected = str(self._group)
        return any(
            pgid == expected and not state.startswith("Z")
            for pgid, state in map(str.split, rows)
        )

"""Distinguish live Darwin process groups from zombie-only groups."""

from __future__ import annotations

import subprocess

__all__ = ["group_has_live_members"]


def group_has_live_members(group: int, timeout: float) -> bool:
    """Check for a non-zombie member of *group* without sending a signal.

    The group is judged only from a complete, successful Darwin listing.
    """
    scan = subprocess.run(
        ["/bin/ps", "-ax", "-o", "pgid=,stat="],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    rows = scan.stdout.strip().splitlines()
    if scan.stderr or not rows:
        raise RuntimeError("Cannot verify worker process group: incomplete ps output")
    expected = str(group)
    return any(
        pgid == expected and not state.startswith("Z")
        for pgid, state in map(str.split, rows)
    )

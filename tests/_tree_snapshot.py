"""Snapshot a directory tree, so a test can prove a refusal changed nothing."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def tree(root: Path) -> dict[str, object]:
    """Return every path under *root* (outside ``.git``): file bytes or its kind."""
    entries: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink():
            entries[str(relative)] = ("link", str(path.readlink()))
        elif stat.S_ISFIFO(path.stat().st_mode):
            entries[str(relative)] = "fifo"
        elif path.is_dir():
            entries[str(relative)] = "dir"
        else:
            entries[str(relative)] = path.read_bytes()
    return entries

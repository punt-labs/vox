#!/usr/bin/env python3
"""Print the requirement that installs a package exactly as ``uv.lock`` pins it.

A wheel's metadata has only a range of versions. ``uv tool install`` reads that and
not the lock, so an install that must match the lock has to name the package again.
"""

from __future__ import annotations

import re
import subprocess
import sys


def locked_requirement(name: str) -> str:
    """Return the pinned version or commit of ``name`` as a requirement.

    Raises:
        LookupError: The lock of the project in the current folder has no ``name``.
    """
    export = subprocess.check_output(
        [
            *("uv", "export", "--frozen", "--no-default-groups", "--no-emit-project"),
            *("--no-hashes", "--no-annotate", "--no-header"),
        ],
        text=True,
    )
    for line in export.splitlines():
        if re.match(rf"{re.escape(name)}(==| @ )", line):
            return line
    msg = f"uv.lock has no {name}"
    raise LookupError(msg)


if __name__ == "__main__":
    print(locked_requirement(sys.argv[1]))

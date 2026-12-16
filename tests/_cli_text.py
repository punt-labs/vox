"""Plain text of rendered CLI output, for tests that match flag names in it.

Typer forces a color terminal when ``GITHUB_ACTIONS``, ``FORCE_COLOR`` or
``PY_COLORS`` is set, so in CI the help and error panels carry ANSI escape
codes that split a flag such as ``--name`` and a substring match fails there
while passing locally. Tests match against :func:`plain` instead.
"""

from __future__ import annotations

import re

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(output: str) -> str:
    """Return *output* with its ANSI color and style codes removed."""
    return _ANSI.sub("", output)

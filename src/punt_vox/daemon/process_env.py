"""The common process environment, independent of harness credentials."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:  # annotation-only -- kept off the runtime import graph (PY-TS-7)
    from collections.abc import Container, Mapping

__all__ = ["child_environment"]

_NAMES: Final = frozenset(
    {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR"}
)
_PREFIXES: Final = ("LC_", "XDG_")


def child_environment(
    parent: Mapping[str, str], *, also: Container[str] = ()
) -> dict[str, str]:
    """Return the part of *parent* a child process may inherit.

    That is the process, locale and XDG settings; a harness adds its own
    credential names through *also*, never by widening this base.
    """
    return {
        name: value
        for name, value in parent.items()
        if name in _NAMES or name.startswith(_PREFIXES) or name in also
    }

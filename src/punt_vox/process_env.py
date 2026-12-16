"""The common process environment, independent of harness credentials."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:  # annotation-only -- kept off the runtime import graph (PY-TS-7)
    from collections.abc import Container, Mapping


@final
class ProcessEnv:
    """A parent environment, of which only basic settings pass to a child.

    The base is the process, locale and XDG settings; a harness adds its own
    credential names through *also*, never by widening this base.
    """

    __slots__ = ("_also", "_parent")
    NAMES = frozenset(
        {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR"}
    )
    PREFIXES = ("LC_", "XDG_")
    _parent: Mapping[str, str]
    _also: Container[str]

    def __new__(cls, parent: Mapping[str, str], *, also: Container[str] = ()) -> Self:
        """Wrap *parent*, the environment a child would otherwise inherit."""
        self = super().__new__(cls)
        self._parent = parent
        self._also = also
        return self

    def admitted(self) -> dict[str, str]:
        """Return the parent's base variables plus the names in *also*."""
        return dict(
            filter(partial(ProcessEnv._admits, self._also), self._parent.items())
        )

    @staticmethod
    def _admits(also: Container[str], item: tuple[str, str]) -> bool:
        name, _value = item
        return ProcessEnv._base(name) or name in also

    @staticmethod
    def _base(name: str) -> bool:
        return name in ProcessEnv.NAMES or name.startswith(ProcessEnv.PREFIXES)

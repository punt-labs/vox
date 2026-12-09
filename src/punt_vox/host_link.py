"""Decide whether a write to a host file may follow the link the host may be.

A ``CLAUDE.md`` that is a symlink is followed only when its target lies in the
host's own directory or below it (``CLAUDE.md -> AGENTS.md``,
``CLAUDE.md -> docs/AGENTS.md``). Any other link is refused, so a checkout
cannot make vox rewrite a file outside it -- ``CLAUDE.md -> ../victim.txt`` or
``CLAUDE.md -> ~/.bashrc`` -- by linking the host there
(``tool-enable-disable.md`` TED-15).
"""

from __future__ import annotations

import errno
from typing import TYPE_CHECKING, ClassVar, Self, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["HostLink"]


@final
class HostLink:
    """The file a write to one host path replaces, checked for containment."""

    __slots__ = ("_host",)

    _host: Path

    # A chain longer than the kernel follows is a loop; strict resolution
    # already refused any real loop before a chain is walked.
    _MAX_HOPS: ClassVar[int] = 40

    def __new__(cls, host: Path) -> Self:
        """Bind the host path as written, never its resolved target."""
        self = super().__new__(cls)
        self._host = host
        return self

    @property
    def host(self) -> Path:
        """Return the host path as written."""
        return self._host

    def write_target(self) -> Path:
        """Return the file a write to the host replaces: it, or the file it links to.

        Only the host itself is checked; a linked parent directory is resolved
        on both sides of the comparison, so it neither escapes nor refuses.

        Raises:
            ValueError: The host is a link whose target leaves its directory,
                a loop, or a dangling chain whose destination cannot be known.
        """
        if not self._host.is_symlink():
            return self._host
        target = self._resolved()
        if not target.is_relative_to(self._host.parent.resolve()):
            msg = (
                f"{self._name} links outside its directory to {str(target)!r}; "
                "refusing to write through it"
            )
            raise ValueError(msg)
        return target

    def refusal(self) -> str:
        """Return why :meth:`write_target` refuses the host, or "" when it accepts."""
        try:
            self.write_target()
        except ValueError as exc:
            return str(exc)
        return ""

    @property
    def _name(self) -> str:
        """Return the host's file name, control characters escaped."""
        return repr(self._host.name)[1:-1]

    def _resolved(self) -> Path:
        """Return the file the host link ends at, refusing a loop on the way.

        Strict resolution raises on a loop in any component. Only a target that
        does not exist yet falls back to the non-strict result, which a new
        file is written to. Past a missing directory (``missing/../AGENTS.md``)
        non-strict resolution collapses ``..`` lexically and names a file the
        link never reaches, so a dangling target is refused when that named
        file exists, and when any link in the host's chain climbs with ``..``.

        Raises:
            ValueError: The link loops, cannot be resolved, or dangles past a
                missing directory.
        """
        loop = f"{self._name} is a symlink loop; refusing to write through it"
        try:
            return self._host.resolve(strict=True)
        except FileNotFoundError:
            target = self._host.resolve()
        except RuntimeError as exc:
            raise ValueError(loop) from exc
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(loop) from exc
            msg = (
                f"{self._name} links to a path that cannot be resolved "
                f"({exc.strerror}); refusing to write through it"
            )
            raise ValueError(msg) from exc
        if target.is_symlink():
            raise ValueError(loop)
        if target.exists():
            msg = (
                f"{self._name} links through a missing directory onto "
                f"{str(target)!r}; refusing to write through it"
            )
            raise ValueError(msg)
        if self._climbs():
            msg = (
                f"{self._name} is a dangling link whose chain contains '..'; "
                "refusing to write through it"
            )
            raise ValueError(msg)
        return target

    def _climbs(self) -> bool:
        """Return whether any link in the host's chain has a ``..`` component."""
        path = self._host
        for _ in range(self._MAX_HOPS):
            if not path.is_symlink():
                return False
            text = path.readlink()
            if ".." in text.parts:
                return True
            path = path.parent / text
        return False

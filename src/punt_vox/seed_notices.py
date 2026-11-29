"""Hand a write's side notices to the caller that asked for them."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["SeedNotices"]

# None when no caller is collecting: absence is the contract, not a failure.
_collecting: ContextVar[list[str] | None] = ContextVar("vox_seed_notices", default=None)


@final
class SeedNotices:
    """Reasons a write succeeded but left something for the user to fix.

    Seeding a config goes on when the ignore rule for ``vox.local.md`` cannot
    be assured, and enabling goes on when a lock file vox leaves beside a
    personal file cannot be ignored; both log why.  A log line is not enough
    for a caller whose stderr nobody reads, such as the MCP server, so a
    caller that wants the reason opens :meth:`collected` around the write
    and gets every :meth:`report` made beneath it.  With nobody collecting,
    a report goes nowhere and the log line stands alone, which is what a
    hook wants.

    The collector lives in a context variable, so concurrent calls, in
    threads or tasks, each see their own.
    """

    __slots__ = ()

    @staticmethod
    @contextmanager
    def collected() -> Generator[list[str]]:
        """Collect the notices reported while the ``with`` block runs."""
        notices: list[str] = []
        token = _collecting.set(notices)
        try:
            yield notices
        finally:
            _collecting.reset(token)

    @staticmethod
    def report(notice: str) -> None:
        """Hand *notice* to the caller that is collecting, if one is."""
        notices = _collecting.get()
        if notices is not None:
            notices.append(notice)

"""Hand a write's side notices to the caller that asked for them.

A notice is a reason a write succeeded but left something for the user to fix.
Seeding a config goes on when the ignore rule for ``vox.local.md`` cannot
be assured, and enabling goes on when a lock file vox leaves beside a
personal file cannot be ignored; both log why.  A log line is not enough
for a caller whose stderr nobody reads, such as the MCP server, so a
caller that wants the reason opens :func:`collected_notices` around the write
and gets every :func:`report_notice` made beneath it.  With nobody collecting,
a report goes nowhere and the log line stands alone, which is what a
hook wants.

The collector lives in a context variable, so concurrent calls, in
threads or tasks, each see their own.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["collected_notices", "report_notice"]

# None when no caller is collecting: absence is the contract, not a failure.
_collecting: ContextVar[list[str] | None] = ContextVar("vox_seed_notices", default=None)


@contextmanager
def collected_notices() -> Generator[list[str]]:
    """Collect every notice reported while the ``with`` block runs."""
    notices: list[str] = []
    token = _collecting.set(notices)
    try:
        yield notices
    finally:
        _collecting.reset(token)


def report_notice(notice: str) -> None:
    """Hand *notice* to the caller that is collecting, if one is."""
    notices = _collecting.get()
    if notices is not None:
        notices.append(notice)

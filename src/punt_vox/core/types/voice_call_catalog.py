"""The names of the client tools every voice call registers with its agent."""

from __future__ import annotations

from typing import ClassVar, final

__all__ = ["CatalogToolNames"]


@final
class CatalogToolNames:
    """Which tools the daemon registers, known to clients without the daemon.

    The daemon's ``ToolCatalog`` holds the full tool definitions; a client that
    only prices an operation by the number of tools needs the names alone, and
    must not load the daemon to get them. A test keeps the two in step.
    """

    __slots__ = ()
    ALL: ClassVar[tuple[str, ...]] = (
        "start_worker",
        "steer_worker",
        "worker_status",
        "list_workers",
        "stop_worker",
        "remain_silent",
        "search_web",
        "read_docs",
        "session_history",
        "note_handoff",
    )

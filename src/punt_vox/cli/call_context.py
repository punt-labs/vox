"""Inspect the daemon's curated hook context without starting a call."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

type SnapshotQuery = Callable[[str], Coroutine[object, object, dict[str, object]]]

__all__ = ["CallContextCommand"]


@final
class CallContextCommand:
    """Present one session's live hook context, fetched by the query it holds."""

    __slots__ = ("_query",)

    _query: SnapshotQuery

    def __new__(cls, query: SnapshotQuery) -> Self:
        """Fetch a session's snapshot with *query* (one daemon round trip)."""
        self = super().__new__(cls)
        self._query = query
        return self

    def show(
        self,
        session: Annotated[str, typer.Option(help="Hook source's session ID.")],
    ) -> None:
        """Print the session's curated hook snapshot and sequence-gap report."""
        try:
            snapshot = asyncio.run(self._query(session))
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Hook context unavailable: {exc}", err=True)
            raise typer.Exit(1) from None
        typer.echo(json.dumps(snapshot, indent=2))

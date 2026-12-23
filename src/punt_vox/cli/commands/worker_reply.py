"""Send one worker request and print voxd's answer, or why there is none."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from punt_vox.cli.commands.worker_requests import WorkerRequests

__all__ = ["WorkerReply"]


@final
class WorkerReply:
    """Print a worker reply as JSON, or an allowlist one path per line.

    An unreachable or refusing daemon is exit 1 with the reason on stderr.
    """

    __slots__ = ("_requests",)
    _requests: WorkerRequests

    def __new__(cls, requests: WorkerRequests) -> Self:
        """Send every request through *requests*."""
        self = super().__new__(cls)
        self._requests = requests
        return self

    def show(self, operation: str, **fields: str | bool | int) -> None:
        """Print the registry's result for *operation* as indented JSON.

        Raises:
            typer.Exit: Exit 1 when voxd is unreachable or refuses.
        """
        try:
            result = asyncio.run(self._requests.request(operation, **fields))
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Worker unavailable: {exc}", err=True)
            raise typer.Exit(1) from None
        typer.echo(json.dumps(result, indent=2))

    def show_paths(self, operation: str, *, as_json: bool, **fields: str) -> None:
        """Print the allowlist voxd answers, one path per line or a JSON array.

        Raises:
            typer.Exit: Exit 1 when voxd is unreachable, refuses, or answers
                something other than a list.
        """
        try:
            reply = asyncio.run(self._requests.request(operation, **fields))
            paths = self._requests.paths(reply)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"vox: worker {operation}: {exc}", err=True)
            raise typer.Exit(1) from None
        if as_json:
            typer.echo(json.dumps(paths))
            return
        for path in paths:
            typer.echo(path)

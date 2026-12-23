"""The worker allowlist CLI: allow, disallow and repos, all answered by voxd."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.cli.commands.repo_path import RepoPath

if TYPE_CHECKING:
    from punt_vox.cli.commands.worker_reply import WorkerReply

JsonFlag = Annotated[bool, typer.Option("--json", help="Print a JSON array.")]


@final
class WorkerReposCli:
    """Print the daemon's allowlist, one path per line or as a JSON array."""

    __slots__ = ("_reply",)
    _reply: WorkerReply

    def __new__(cls, reply: WorkerReply) -> Self:
        """Ask voxd for the allowlist and print it through *reply*."""
        self = super().__new__(cls)
        self._reply = reply
        return self

    @staticmethod
    def _path(operation: str, typed: str) -> RepoPath:
        """Return PATH as typed, or exit 2 naming why it is not one."""
        try:
            return RepoPath(typed)
        except ValueError as exc:
            typer.echo(f"vox: worker {operation}: {exc}", err=True)
            raise typer.Exit(2) from None

    def allow(self, path: str, *, as_json: JsonFlag = False) -> None:
        """Allow workers in a repository; PATH must be a git top level."""
        try:
            fields = self._path("allow", path).allow_fields()
        except ValueError as exc:
            typer.echo(f"vox: worker allow: {exc}", err=True)
            raise typer.Exit(1) from None
        self._reply.show_paths("allow", as_json=as_json, **fields)

    def disallow(self, path: str, *, as_json: JsonFlag = False) -> None:
        """Remove a repository from the worker allowlist.

        PATH is resolved the way allow resolved it, so the spelling that
        allowed a repository disallows it; the spelling as typed rides along
        when it differs.
        """
        fields = self._path("disallow", path).disallow_fields()
        self._reply.show_paths("disallow", as_json=as_json, **fields)

    def repos(self, *, as_json: JsonFlag = False) -> None:
        """List the repositories workers may start in, one per line."""
        self._reply.show_paths("repos", as_json=as_json)

"""The worker allowlist CLI: allow, disallow and repos, all answered by voxd."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.repo_spellings import RepoSpellings

if TYPE_CHECKING:
    from punt_vox.commands.worker_reply import WorkerReply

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
    def _present(operation: str, path: str) -> str:
        """Refuse a blank PATH by name: resolved, it would name the cwd."""
        if not path.strip():
            typer.echo(f"vox: worker {operation}: PATH must not be blank", err=True)
            raise typer.Exit(2)
        return path

    @staticmethod
    def _resolved(path: str) -> str | None:  # None: the client cannot resolve it.
        """Resolve PATH in the caller's directory, or ``None`` when that fails.

        ``~user`` for an unknown account, or a path resolution the filesystem
        refuses, has no resolved form on this host.
        """
        try:
            return str(Path(path).expanduser().resolve())
        except (RuntimeError, OSError):
            return None

    def allow(self, path: str, *, as_json: JsonFlag = False) -> None:
        """Allow workers in a repository; PATH must be a git top level."""
        typed = WorkerReposCli._present("allow", path)
        resolved = WorkerReposCli._resolved(typed)
        if resolved is None:
            typer.echo(f"vox: worker allow: cannot resolve PATH: {typed}", err=True)
            raise typer.Exit(1)
        self._reply.show_paths("allow", as_json=as_json, project=resolved)

    def disallow(self, path: str, *, as_json: JsonFlag = False) -> None:
        """Remove a repository from the worker allowlist.

        PATH is resolved the way allow resolved it, so the spelling that
        allowed a repository disallows it. The spelling as typed rides along
        when it differs, so a stored entry that does not resolve (one written
        by hand) can still be removed by typing it exactly.
        """
        typed = WorkerReposCli._present("disallow", path)
        resolved = WorkerReposCli._resolved(typed)
        # No resolved form: the typed text is the only spelling the daemon
        # can match, so it goes as the project itself.
        named = (
            RepoSpellings(typed) if resolved is None else RepoSpellings(resolved, typed)
        )
        self._reply.show_paths("disallow", as_json=as_json, **named.fields())

    def repos(self, *, as_json: JsonFlag = False) -> None:
        """List the repositories workers may start in, one per line."""
        self._reply.show_paths("repos", as_json=as_json)

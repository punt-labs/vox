"""Hidden worker CLI; lifecycle and policy live exclusively in voxd."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated, final

import typer

from punt_vox.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.commands.worker_repos import WorkerReposCli
from punt_vox.worker_client import WorkerClient


@final
class WorkerCli:
    """Format daemon replies, without launching local workers."""

    __slots__ = ()

    @staticmethod
    def _run(operation: str, **fields: str | bool | int) -> None:
        try:
            result = asyncio.run(WorkerClient.request(operation, **fields))
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Worker unavailable: {exc}", err=True)
            raise typer.Exit(1) from None
        typer.echo(json.dumps(result, indent=2))

    @staticmethod
    def start(
        task: Annotated[str, typer.Option()],
        project: Annotated[Path, typer.Option()],
        provider: str = "tmux",
        harness: str = "claude",
    ) -> None:
        """Start a worker in an allowlisted repository's new worktree."""
        WorkerCli._run(
            "start",
            task=task,
            project=str(project.expanduser().resolve()),
            provider=provider,
            harness=harness,
        )

    @staticmethod
    def list_workers() -> None:
        """List workers and their retained work product paths."""
        WorkerCli._run("list")

    @staticmethod
    def stop(worker_id: str) -> None:
        """Stop a worker without deleting its worktree or branch."""
        WorkerCli._run("stop", worker_id=worker_id)

    @staticmethod
    def retire(
        worker_id: str,
        *,
        force: Annotated[
            bool,
            typer.Option(
                help=(
                    "Discard unmerged commits, uncommitted changes and "
                    "git-ignored files (.env, build output, scratch notes)."
                )
            ),
        ] = False,
    ) -> None:
        """Remove a finished worker's worktree and branch and clear its record.

        Refuses a running worker, and one whose branch or worktree HEAD has
        commits the default branch lacks, whose worktree has uncommitted
        changes, or which holds git-ignored files, unless forced.
        """
        WorkerCli._run("retire", worker_id=worker_id, force=force)

    @staticmethod
    def steer(
        worker_id: str,
        words: str,
        *,
        urgent: bool = False,
        choice: str | None = None,  # None submits ordinary follow-up text.
        prompt_seq: int
        | None = None,  # None is ordinary text, not a permission answer.
    ) -> None:
        """Send literal input and await acknowledgement, optionally interrupting."""
        fields: dict[str, str | bool | int] = {"worker_id": worker_id, "words": words}
        fields["urgent"] = urgent
        if choice is not None:
            fields["choice"] = choice
        if prompt_seq is not None:
            fields["prompt_seq"] = prompt_seq
        WorkerCli._run("steer", **fields)

    @staticmethod
    def build_app() -> typer.Typer:
        """Register the hidden control group."""
        app = typer.Typer(help="Control background coding workers.")
        app.command("start")(WorkerCli.start)
        app.command("list")(WorkerCli.list_workers)
        app.command("stop")(WorkerCli.stop)
        app.command("retire")(WorkerCli.retire)
        app.command("steer")(WorkerCli.steer)
        WorkerReposCli.register(app)
        return app

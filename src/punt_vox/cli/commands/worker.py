"""Hidden worker CLI; lifecycle and policy live exclusively in voxd."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.cli.commands.worker_reply import WorkerReply
from punt_vox.cli.commands.worker_repos import WorkerReposCli

if TYPE_CHECKING:
    from punt_vox.cli.commands.worker_requests import WorkerRequests


@final
class WorkerCli:
    """Format daemon replies, without launching local workers."""

    __slots__ = ("_reply",)
    _reply: WorkerReply

    def __new__(cls, requests: WorkerRequests) -> Self:
        """Send every worker verb through *requests* and print its reply."""
        self = super().__new__(cls)
        self._reply = WorkerReply(requests)
        return self

    def start(
        self,
        task: Annotated[str, typer.Option()],
        project: Annotated[Path, typer.Option()],
        provider: str = "tmux",
        harness: str = "claude",
    ) -> None:
        """Start a worker in an allowlisted repository's new worktree."""
        self._reply.show(
            "start",
            task=task,
            project=str(project.expanduser().resolve()),
            provider=provider,
            harness=harness,
        )

    def list_workers(self) -> None:
        """List workers and their retained work product paths."""
        self._reply.show("list")

    def stop(self, worker_id: str) -> None:
        """Stop a worker without deleting its worktree or branch."""
        self._reply.show("stop", worker_id=worker_id)

    def retire(
        self,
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
        self._reply.show("retire", worker_id=worker_id, force=force)

    def steer(
        self,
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
        self._reply.show("steer", **fields)

    def build_app(self) -> typer.Typer:
        """Register the hidden control group."""
        app = typer.Typer(help="Control background coding workers.")
        app.command("start")(self.start)
        app.command("list")(self.list_workers)
        app.command("stop")(self.stop)
        app.command("retire")(self.retire)
        app.command("steer")(self.steer)
        repos = WorkerReposCli(self._reply)
        app.command("allow")(repos.allow)
        app.command("disallow")(repos.disallow)
        app.command("repos")(repos.repos)
        return app

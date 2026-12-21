"""Validate the fields of a worker tool request the way the operation will."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.contracts import ProjectAllowlist

__all__ = ["NO_REPOS", "ToolFields"]

NO_REPOS: Final = (
    "no repository is allowlisted for workers; "
    "run `vox worker allow <path>` on the daemon host"
)


@final
class ToolFields:
    """Read the required fields of a request, or raise why it cannot run."""

    __slots__ = ("_arguments",)
    _arguments: dict[str, object]

    def __new__(cls, arguments: dict[str, object]) -> Self:
        """Create the reader for one tool request's ``arguments``."""
        self = super().__new__(cls)
        self._arguments = arguments
        return self

    def text(self, field: str) -> str:
        """Return a non-empty string field."""
        value = self._arguments.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        return value

    def start(self, projects: ProjectAllowlist) -> tuple[str, str]:
        """Return the validated task and project, or raise why nothing can start."""
        task = self.text("task")
        allowlisted = list(projects.repos())
        if not allowlisted:  # Whatever was named: nothing can start.
            raise ValueError(NO_REPOS)
        project = self._arguments.get("project")
        if project is None:  # Several repos, so no default was filled in.
            raise ValueError(f"name a project; allowlisted: {allowlisted}")
        if not isinstance(project, str):
            raise ValueError("project must be a string")
        return task, project

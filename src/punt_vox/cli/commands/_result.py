"""Shared types for the commands layer: ``CommandResult``, ``Ctx``, ``SwitchList``.

Every command function in :mod:`punt_vox.cli.commands` takes a :class:`Ctx`
and returns a :class:`CommandResult`. The CLI wrapper in
:mod:`punt_vox.__main__` interprets the result (JSON vs human text, exit
codes); library callers inspect the fields directly.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from punt_vox.cli.commands.selection_client import SelectionClient


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of a command invocation.

    Attributes:
        text: Human-readable output for the CLI's text mode and stderr on error.
        json_data: JSON-serializable payload for the CLI's ``--json`` mode.
            ``None`` means the CLI falls back to ``text``.
        error: ``True`` signals a user-facing failure (invalid input, missing
            resource, daemon unreachable). The CLI reports through stderr
            and exits with ``exit_code``. Programmer errors and violated
            invariants still raise per python.md Error Handling.
        exit_code: The process exit code the CLI adapter emits when ``error``
            is ``True``. Ignored on success. Convention: ``1`` for user-facing
            failures, matching the daemon-error and MCP-tool envelope shapes.
    """

    text: str
    json_data: dict[str, object] | None = None
    error: bool = False
    exit_code: int = 0

    @classmethod
    def failure(cls, message: str) -> Self:
        """Build a standard CLI failure with an unprefixed JSON message."""
        return cls(
            text=f"Error: {message}",
            json_data={"error": message},
            error=True,
            exit_code=1,
        )

    @classmethod
    def usage(cls, message: str) -> Self:
        """Build the failure of a command line that cannot be run (exit code 2)."""
        return replace(cls.failure(message), exit_code=2)


@dataclass(frozen=True, slots=True)
class Ctx:
    """Collaborators shared by every command function.

    Attributes:
        client: The daemon. ``provider``, ``model`` and ``voice`` change the
            choice through its ``select_voice`` call and list a roster through
            ``voices``.
        repo: The absolute root of the repo the command runs in, which the
            daemon keeps this repo's choice under; ``None`` outside any repo,
            where the command acts on the machine default.
    """

    client: SelectionClient
    repo: str | None  # None: outside a git repo, so the machine default.


@dataclass(frozen=True, slots=True)
class SwitchList:
    """A switch tool's roster with the current selection marked.

    The three switch commands (``model``, ``provider``, ``voice``) all list a
    set of names and mark the one in effect. Holding the pair as a value type
    lets each command render both the human line and the JSON payload without
    duplicating the ``(current)`` sigil across the layer.
    """

    names: tuple[str, ...]
    current: str | None

    def render(self, empty_message: str = "") -> str:
        """Return the human-readable listing, or *empty_message* when empty."""
        if not self.names:
            return empty_message
        return "\n".join(
            f"{n} (current)" if n == self.current else n for n in self.names
        )

    def payload(self) -> dict[str, object]:
        """Return the ``--json`` payload the CLI emits for this listing."""
        return {"names": list(self.names), "current": self.current}

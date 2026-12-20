"""How long ``vox call teardown`` may take."""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.types.voice_call_catalog import CatalogToolNames

__all__ = ["TeardownBudget"]


@final
class TeardownBudget:
    """The time voxd's teardown is given, priced by what it has to delete.

    Teardown deletes the agent and every catalog tool of the current
    registration and of one replaced one, serially. Each delete is an ownership
    read then a delete, each up to the provider's 10 s limit: 2 generations x
    (the agent and each tool) x 2 requests x 10 s, plus a minute for locking and
    I/O, so a slow batch still returns the ids it refused.
    """

    __slots__ = ("_tools",)
    _tools: tuple[str, ...]

    def __new__(cls, tools: tuple[str, ...] = CatalogToolNames.ALL) -> Self:
        """Price a teardown of the agent and *tools*, by default voxd's catalog."""
        self = super().__new__(cls)
        self._tools = tools
        return self

    def seconds(self) -> float:
        """Return the budget for deleting the agent and every held tool."""
        return 2 * (1 + len(self._tools)) * 2 * 10.0 + 60.0

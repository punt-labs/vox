"""How long ``vox call teardown`` may take."""

from __future__ import annotations

from typing import final

from punt_vox.types_voice_call_catalog import CatalogToolNames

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

    __slots__ = ()

    @staticmethod
    def seconds() -> float:
        """Return the budget for the catalog voxd registers."""
        return 2 * (1 + len(CatalogToolNames.ALL)) * 2 * 10.0 + 60.0

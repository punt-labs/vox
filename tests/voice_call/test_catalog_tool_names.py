"""The client-side tool names stay in step with the daemon's tool catalog."""

from __future__ import annotations

from punt_vox.cli.commands.voice_call_teardown import TeardownBudget
from punt_vox.core.types.voice_call_catalog import CatalogToolNames
from punt_vox.daemon.voice_call.tool_catalog import ToolCatalog


def test_names_match_the_daemon_catalog() -> None:
    assert tuple(tool.name for tool in ToolCatalog.TOOLS) == CatalogToolNames.ALL


def test_teardown_budget_prices_every_catalog_tool() -> None:
    expected = 2 * (1 + len(ToolCatalog.TOOLS)) * 2 * 10.0 + 60.0
    assert TeardownBudget().seconds() == expected


def test_teardown_budget_grows_with_the_tools_it_deletes() -> None:
    assert TeardownBudget(()).seconds() == 2 * 1 * 2 * 10.0 + 60.0
    assert TeardownBudget(("a", "b")).seconds() == 2 * 3 * 2 * 10.0 + 60.0

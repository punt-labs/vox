"""Parity: ``vox {model, provider, voice}`` and ``mic:*`` expose the same verbs.

The field-by-field comparison of what each surface reads and writes is gone:
the CLI no longer touches config, it sends the daemon one ``select_voice``
request (see ``tests/commands/test_selection_commands.py``).
"""

from __future__ import annotations

import asyncio

from punt_vox.__main__ import app


def test_all_three_surfaces_expose_the_same_verbs() -> None:
    """A verb on one surface and not the other is a hole in the contract."""
    import punt_vox.mcp.server as srv

    cli_verbs = {c.name for c in app.registered_commands if c.name is not None}
    mcp_names = {tool.name for tool in asyncio.run(srv.mcp.list_tools())}

    for verb in ("model", "provider", "voice"):
        assert verb in cli_verbs, f"CLI missing verb: {verb}"
        assert verb in mcp_names, f"MCP missing verb: {verb}"

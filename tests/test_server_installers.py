"""The ``mic:enablement`` tool reaches the installer ``vox mcp`` hands the server."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import patch

from _installers import INSTALLERS

from punt_vox.mcp import server
from punt_vox.setup.installer_registry import InstallerRegistry

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_the_registry_from_start_up_enables_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "punt_vox.setup.enablement_wiring.find_repo_root", lambda: tmp_path
    )
    with (
        patch("punt_vox.mcp.config_dir.ConfigDir.resolve", return_value=None),
        patch.object(server.mcp, "run"),
        patch.object(server, "_session"),
        patch.object(server, "_installers"),
        patch.object(server, "configure_client_logging"),
    ):
        server.run_server(INSTALLERS)
        reply = json.loads(server._enablement_tool.dispatch("enable", "project"))

    assert reply["enabled"] is True
    assert "@.punt-labs/vox/CLAUDE.md" in (tmp_path / "CLAUDE.md").read_text()
    assert (tmp_path / ".claude" / "settings.json").is_file()


def test_a_call_before_start_up_fails_loudly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no installer registered the tool answers an error and writes nothing.

    The tool never raises across its boundary, so FastMCP never sees the
    lookup fault; it never enables half of vox either.
    """
    monkeypatch.setattr(
        "punt_vox.setup.enablement_wiring.find_repo_root", lambda: tmp_path
    )
    with patch.object(server, "_installers", InstallerRegistry()):
        reply = json.loads(server._enablement_tool.dispatch("enable", "project"))
    assert "claude-code" in reply["error"]
    assert list(tmp_path.iterdir()) == []

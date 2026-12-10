"""Enable writes exactly vox's ask set in either scope, and disable removes it.

A tool's ask set is install, uninstall, enable, disable and mcp, plus vox's
desktop, plus the daemon's mutating verbs (install, uninstall, start, stop and
restart), plus the MCP enablement tool, which changes enablement just as the
``vox enable`` and ``vox disable`` CLI verbs do. Everything else -- the daemon's
status and the cache included -- runs unprompted under the broad allow.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from _vox_repos import init_repo_with_baseline

from punt_vox.enablement import RepoEnablement

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement_state import EnablementScope

_ASK = sorted(
    (
        "Bash(vox install:*)",
        "Bash(vox uninstall:*)",
        "Bash(vox enable:*)",
        "Bash(vox disable:*)",
        "Bash(vox mcp:*)",
        "Bash(vox desktop:*)",
        "Bash(vox daemon install:*)",
        "Bash(vox daemon uninstall:*)",
        "Bash(vox daemon start:*)",
        "Bash(vox daemon stop:*)",
        "Bash(vox daemon restart:*)",
        "mcp__plugin_vox_mic__enablement",
    )
)
_ALLOW = sorted(("Bash(vox:*)", "mcp__plugin_vox_mic__*", "Skill(vox:*)"))
_SETTINGS: tuple[tuple[EnablementScope, str], ...] = (
    ("project", "settings.json"),
    ("local", "settings.local.json"),
)
_UNRELATED: dict[str, object] = {
    "model": "opus",
    "permissions": {
        "allow": ["Bash(ls:*)", "Read"],
        "ask": ["Bash(git push:*)"],
        "deny": ["Bash(rm:*)"],
    },
}


def _repo(tmp_path: Path) -> Path:
    """Return a git repository one level below *tmp_path*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    return init_repo_with_baseline(repo)


def _permissions(settings: Path) -> dict[str, list[str]]:
    """Return the ``permissions`` object of the settings file at *settings*."""
    document = json.loads(settings.read_text(encoding="utf-8"))
    return dict(document["permissions"])


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_enable_writes_exactly_the_ask_set(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)

    RepoEnablement.for_repo(repo, scope=scope).enable()

    assert _permissions(repo / ".claude" / name)["ask"] == _ASK


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_enable_allows_each_surface_broadly(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)

    RepoEnablement.for_repo(repo, scope=scope).enable()

    assert _permissions(repo / ".claude" / name)["allow"] == _ALLOW


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_disable_removes_the_ask_and_allow_sets_and_nothing_else(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)
    settings = repo / ".claude" / name
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(_UNRELATED), encoding="utf-8")
    enablement = RepoEnablement.for_repo(repo, scope=scope)

    enablement.enable()
    enablement.disable()

    assert json.loads(settings.read_text(encoding="utf-8")) == _UNRELATED

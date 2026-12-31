"""Enable writes exactly vox's ask set in either scope, and disable removes it.

The ask set is install, uninstall and mcp, plus vox's desktop, plus
``disable --purge``, which deletes data. Turning vox on or off never prompts, on
the CLI or through the MCP enablement tool, so enable and disable both remove
those three ask rules, and the other retired ones, by exact value. Everything
else runs unprompted under the broad allow.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from _installers import INSTALLERS
from _vox_repos import init_repo_with_baseline

from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.enablement_status import EnablementScope

_ASK = sorted(
    (
        "Bash(vox install:*)",
        "Bash(vox uninstall:*)",
        "Bash(vox disable *--purge*)",
        "Bash(vox mcp:*)",
        "Bash(vox desktop:*)",
    )
)
_RETIRED = (
    "Bash(vox -*)",
    "Bash(vox cache:*)",
    "Bash(vox daemon:*)",
    "Bash(vox disable:*)",
    "Bash(vox enable:*)",
    "mcp__plugin_vox_mic__enablement",
)
# Rules vox never wrote, each close to one it did.
_NOT_OURS = (
    "Bash(git push:*)",
    "Bash(vox enable --refresh)",
    "Bash(vox say:*)",
    "mcp__plugin_vox-dev_mic__enablement",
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

    RepoEnablements(repo, INSTALLERS).scoped(scope).enable()

    assert _permissions(repo / ".claude" / name)["ask"] == _ASK


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_enable_allows_each_surface_broadly(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)

    RepoEnablements(repo, INSTALLERS).scoped(scope).enable()

    assert _permissions(repo / ".claude" / name)["allow"] == _ALLOW


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_disable_removes_the_ask_and_allow_sets_and_nothing_else(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)
    settings = repo / ".claude" / name
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(_UNRELATED), encoding="utf-8")
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)

    enablement.enable()
    enablement.disable()

    assert json.loads(settings.read_text(encoding="utf-8")) == _UNRELATED


def _seed_old_rules(settings: Path) -> None:
    """Write a settings file holding every retired rule among unrelated ones."""
    settings.parent.mkdir(exist_ok=True)
    ask = sorted((*_RETIRED, *_NOT_OURS))
    settings.write_text(json.dumps({"permissions": {"ask": ask}}), encoding="utf-8")


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_enable_removes_the_retired_ask_rules(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)
    _seed_old_rules(repo / ".claude" / name)

    RepoEnablements(repo, INSTALLERS).scoped(scope).enable()

    ask = _permissions(repo / ".claude" / name)["ask"]
    assert sorted(ask) == sorted((*_ASK, *_NOT_OURS))


@pytest.mark.parametrize(("scope", "name"), _SETTINGS)
def test_disable_removes_the_retired_ask_rules(
    tmp_path: Path, scope: EnablementScope, name: str
) -> None:
    repo = _repo(tmp_path)
    _seed_old_rules(repo / ".claude" / name)

    RepoEnablements(repo, INSTALLERS).scoped(scope).disable()

    assert _permissions(repo / ".claude" / name)["ask"] == sorted(_NOT_OURS)


@pytest.mark.parametrize("verb", ["enable", "disable"])
def test_personal_scope_in_an_enabled_repo_cleans_only_its_own_file(
    tmp_path: Path, verb: str
) -> None:
    repo = _repo(tmp_path)
    enablements = RepoEnablements(repo, INSTALLERS)
    enablements.scoped("project").enable()
    shared = repo / ".claude" / "settings.json"
    personal = repo / ".claude" / "settings.local.json"
    _seed_old_rules(shared)
    _seed_old_rules(personal)
    before = shared.read_bytes()

    enablement = enablements.scoped("local")
    enablement.enable() if verb == "enable" else enablement.disable()

    assert not set(_RETIRED) & set(_permissions(personal)["ask"])
    assert shared.read_bytes() == before

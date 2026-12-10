"""Enable and disable refuse an unsafe path before they change any file.

Each case plants something vox must not write through -- a host linked into
vox's own directory under another spelling, a marker that is a link or a
directory, a ``.gitignore`` that is not a regular file -- snapshots the whole
tree, runs the action, and requires the refusal with the tree unchanged.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import git
from _tree_snapshot import tree
from _vox_repos import init_repo_with_baseline

from punt_vox.enablement import RepoEnablement

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.enablement_state import EnablementScope

_HOSTS: dict[str, str] = {"project": "CLAUDE.md", "local": "CLAUDE.local.md"}
_SCOPES: tuple[EnablementScope, ...] = ("project", "local")
_DEPOSITS = (".punt-labs/vox", ".punt-labs/local/vox")


def _repo(tmp_path: Path) -> Path:
    """Return a git repository with vox's ignore baseline committed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    return init_repo_with_baseline(repo)


def _upper_leaf(deposit: str) -> str:
    """Spell the deposit's last directory in capitals: ``.punt-labs/VOX``."""
    head, _, leaf = deposit.rpartition("/")
    return f"{head}/{leaf.upper()}/CLAUDE.md"


def _title_root(deposit: str) -> str:
    """Spell ``.punt-labs`` as ``.Punt-Labs`` and the guide in lower case."""
    return deposit.replace(".punt-labs", ".Punt-Labs", 1) + "/claude.md"


@pytest.mark.parametrize("scope", _SCOPES)
@pytest.mark.parametrize("deposit", _DEPOSITS)
@pytest.mark.parametrize("spelling", [_upper_leaf, _title_root])
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_a_host_linked_into_a_deposit_under_another_spelling_is_refused(
    tmp_path: Path,
    scope: EnablementScope,
    deposit: str,
    spelling: Callable[[str], str],
    action: str,
) -> None:
    repo = _repo(tmp_path)
    RepoEnablement.for_repo(repo, scope=scope).enable()
    for directory in _DEPOSITS:
        (repo / directory).mkdir(parents=True, exist_ok=True)
    host = repo / _HOSTS[scope]
    host.unlink()
    host.symlink_to(spelling(deposit))
    before = tree(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)

    with pytest.raises(ValueError, match="links into vox's own directory"):
        if action == "enable":
            enablement.enable()
        else:
            enablement.disable()

    assert tree(tmp_path) == before


def _plant_link(path: Path, outside: Path) -> None:
    """Put a link at *path* to a file in *outside*, beside the repository."""
    target = outside / "outside.txt"
    target.write_text("*.log\n", encoding="utf-8")
    path.symlink_to(target)


def _plant_directory(path: Path, outside: Path) -> None:
    """Put a non-empty directory at *path*."""
    del outside
    path.mkdir()
    (path / "kept").write_text("kept\n", encoding="utf-8")


_MARKERS: dict[str, tuple[str, ...]] = {
    "project": (".punt-labs/vox/enabled", ".punt-labs/vox/opt-out"),
    "local": (".punt-labs/local/vox/enabled", ".punt-labs/local/vox/disabled"),
}


@pytest.mark.parametrize("scope", _SCOPES)
@pytest.mark.parametrize("action", ["enable", "disable"])
@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize("plant", [_plant_link, _plant_directory])
def test_an_unwritable_marker_is_refused_before_any_write(
    tmp_path: Path,
    scope: EnablementScope,
    action: str,
    which: int,
    plant: Callable[[Path, Path], None],
) -> None:
    repo = _repo(tmp_path)
    marker = repo / _MARKERS[scope][which]
    marker.parent.mkdir(parents=True, exist_ok=True)
    plant(marker, tmp_path)
    before = tree(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)

    with pytest.raises(ValueError, match=re.escape(str(marker))):
        if action == "enable":
            enablement.enable()
        else:
            enablement.disable()

    assert tree(tmp_path) == before


@pytest.mark.parametrize("plant", [_plant_link, _plant_directory])
def test_an_unwritable_gitignore_is_refused_before_any_write(
    tmp_path: Path, plant: Callable[[Path, Path], None]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet", "--template=")
    gitignore = repo / ".gitignore"
    plant(gitignore, tmp_path)
    before = tree(tmp_path)

    with pytest.raises(ValueError, match=re.escape(str(gitignore))):
        RepoEnablement.for_repo(repo, scope="project").enable()

    assert tree(tmp_path) == before

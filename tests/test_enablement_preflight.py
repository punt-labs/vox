"""Enable and disable refuse an unsafe path before they change any file.

Each case plants something vox must not write through -- a host linked into
vox's own directory under another spelling, a marker that is a link or a
directory, a ``.gitignore`` that is not a regular file -- snapshots the whole
tree, runs the action, and requires the refusal with the tree unchanged.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import clean_git_env, git
from _tree_snapshot import tree
from _vox_repos import init_repo_with_baseline

from punt_vox.enablement import RepoEnablement
from punt_vox.tool_owned_file import ToolOwnedFile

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


def _enable(enablement: RepoEnablement) -> object:
    return enablement.enable()


def _enable_clearing_opt_out(enablement: RepoEnablement) -> object:
    return enablement.enable(clear_opt_out=True)


def _disable(enablement: RepoEnablement) -> object:
    return enablement.disable()


def _disable_opting_out(enablement: RepoEnablement) -> object:
    return enablement.disable(opt_out=True)


_SHARED_MARKER = ".punt-labs/vox/enabled"

# (scope, marker, the call that writes or removes it, project enabled first)
_TOUCHED: tuple[
    tuple[EnablementScope, str, Callable[[RepoEnablement], object], bool], ...
] = (
    ("project", _SHARED_MARKER, _enable, False),
    ("project", _SHARED_MARKER, _disable, False),
    ("project", ".punt-labs/vox/opt-out", _enable_clearing_opt_out, False),
    ("project", ".punt-labs/vox/opt-out", _disable_opting_out, False),
    ("local", ".punt-labs/local/vox/enabled", _enable, False),
    ("local", ".punt-labs/local/vox/enabled", _disable, False),
    ("local", ".punt-labs/local/vox/disabled", _enable, False),
    # Local disable writes ``disabled`` only over a project-scope enable.
    ("local", ".punt-labs/local/vox/disabled", _disable, True),
)


@pytest.mark.parametrize(("scope", "name", "call", "shared"), _TOUCHED)
@pytest.mark.parametrize("plant", [_plant_link, _plant_directory])
def test_an_unwritable_marker_is_refused_before_any_write(
    tmp_path: Path,
    scope: EnablementScope,
    name: str,
    call: Callable[[RepoEnablement], object],
    shared: bool,
    plant: Callable[[Path, Path], None],
) -> None:
    repo = _repo(tmp_path)
    if shared:
        (repo / _SHARED_MARKER).parent.mkdir(parents=True)
        (repo / _SHARED_MARKER).write_text("on\n", encoding="utf-8")
    marker = repo / name
    marker.parent.mkdir(parents=True, exist_ok=True)
    plant(marker, tmp_path)
    before = tree(tmp_path)

    with pytest.raises(ValueError, match=re.escape(str(marker))):
        call(RepoEnablement.for_repo(repo, scope=scope))

    assert tree(tmp_path) == before


# (scope, marker, a call that neither writes nor removes it)
_UNTOUCHED: tuple[
    tuple[EnablementScope, str, Callable[[RepoEnablement], object]], ...
] = (
    ("project", ".punt-labs/vox/opt-out", _disable),
    ("project", ".punt-labs/vox/opt-out", _enable),
    ("local", ".punt-labs/local/vox/disabled", _disable),
)


@pytest.mark.parametrize(("scope", "name", "call"), _UNTOUCHED)
def test_a_marker_the_call_leaves_alone_is_not_checked(
    tmp_path: Path,
    scope: EnablementScope,
    name: str,
    call: Callable[[RepoEnablement], object],
) -> None:
    repo = _repo(tmp_path)
    marker = repo / name
    marker.parent.mkdir(parents=True, exist_ok=True)
    _plant_directory(marker, tmp_path)

    call(RepoEnablement.for_repo(repo, scope=scope))

    assert (marker / "kept").read_text(encoding="utf-8") == "kept\n"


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


def test_a_temp_file_left_in_the_project_deposit_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    RepoEnablement.for_repo(repo, scope="project").enable()
    marker = repo / ".punt-labs" / "vox" / "opt-out"

    # A process killed between the temp write and the rename leaves the temp:
    # no rename, and no cleanup.
    def killed(_self: Path, _target: Path) -> Path:
        raise SystemExit(137)

    def kept(_self: Path, *, missing_ok: bool = False) -> None:
        del missing_ok

    with monkeypatch.context() as patched:
        patched.setattr(Path, "replace", killed)
        patched.setattr(Path, "unlink", kept)
        with pytest.raises(SystemExit):
            ToolOwnedFile(marker, repo).write("x\n")

    (left,) = marker.parent.glob(".opt-out.*.tmp")
    ignored = subprocess.run(
        ["git", "check-ignore", "--quiet", str(left)],
        cwd=repo,
        env=clean_git_env(),
        check=False,
    )
    assert ignored.returncode == 0


def test_the_temp_rule_does_not_hide_a_shipped_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    RepoEnablement.for_repo(repo, scope="project").enable()
    for name in ("CLAUDE.md", "enabled", ".vendored-manifest", ".notes.tmp"):
        path = repo / ".punt-labs" / "vox" / name
        path.touch()
        ignored = subprocess.run(
            ["git", "check-ignore", "--quiet", str(path)],
            cwd=repo,
            env=clean_git_env(),
            check=False,
        )
        assert ignored.returncode == 1, name

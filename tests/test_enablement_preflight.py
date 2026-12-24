"""Enable and disable refuse an unsafe path before they change any file.

Each case plants something vox must not write through -- a host linked into
vox's own directory under another spelling, a marker that is a link or a
directory, a ``.gitignore`` that is not a regular file -- snapshots the whole
tree, runs the action, and requires the refusal with the tree unchanged.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import git
from _installers import INSTALLERS
from _tree_snapshot import tree
from _vox_repos import init_repo_with_baseline

from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.enablement_status import EnablementScope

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
    RepoEnablements(repo, INSTALLERS).scoped(scope).enable()
    for directory in _DEPOSITS:
        (repo / directory).mkdir(parents=True, exist_ok=True)
    host = repo / _HOSTS[scope]
    host.unlink()
    host.symlink_to(spelling(deposit))
    before = tree(tmp_path)
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)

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
    ("local", ".punt-labs/local/vox/enabled", _enable, True),
    ("local", ".punt-labs/local/vox/disabled", _disable, False),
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
        call(RepoEnablements(repo, INSTALLERS).scoped(scope))

    assert tree(tmp_path) == before


# (scope, marker, a call that neither writes nor removes it)
_UNTOUCHED: tuple[
    tuple[EnablementScope, str, Callable[[RepoEnablement], object]], ...
] = (
    ("project", ".punt-labs/vox/opt-out", _disable),
    ("project", ".punt-labs/vox/opt-out", _enable),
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

    call(RepoEnablements(repo, INSTALLERS).scoped(scope))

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
        RepoEnablements(repo, INSTALLERS).scoped("project").enable()

    assert tree(tmp_path) == before


def _is_case_insensitive(directory: Path) -> bool:
    """Return whether *directory* is on a filesystem that ignores case."""
    probe = directory / "Case-Probe"
    probe.write_bytes(b"")
    try:
        return (directory / "case-probe").exists()
    finally:
        probe.unlink()


def test_a_local_refresh_never_removes_a_tracked_file_under_another_case(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    directory = repo / ".punt-labs" / "local" / "vox"
    tracked = directory / "notes.md"
    tracked.write_text("committed notes\n", encoding="utf-8")
    git(repo, "add", "--force", str(tracked))
    git(repo, "commit", "--quiet", "-m", "track notes")
    if not _is_case_insensitive(directory):
        # Here notes.MD is a separate file; it is kept as well, because a
        # case variant of a tracked name is taken for the tracked file.
        (directory / "notes.MD").write_text("a separate retired file\n", "utf-8")
    inventory = directory / ".vendored-manifest"
    inventory.write_text(".vendored-manifest\nCLAUDE.md\nnotes.MD\n", "utf-8")
    before = tree(tmp_path)

    with pytest.raises(ValueError, match=r"(?i)notes\.md is tracked in git"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable(refresh=True)

    assert tree(tmp_path) == before


_WRITTEN: tuple[tuple[EnablementScope, str], ...] = (
    ("project", ".claude/settings.json"),
    ("project", ".claude/Settings.JSON"),
    ("project", ".gitignore"),
    ("local", ".claude/settings.local.json"),
    ("local", ".claude/SETTINGS.local.json"),
)


@pytest.mark.parametrize(("scope", "target"), _WRITTEN)
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_a_host_linked_to_a_file_vox_writes_is_refused(
    tmp_path: Path, scope: EnablementScope, target: str, action: str
) -> None:
    repo = _repo(tmp_path)
    settings = (
        repo
        / ".claude"
        / ("settings.json" if scope == "project" else "settings.local.json")
    )
    settings.parent.mkdir()
    settings.write_text('{"permissions": {"allow": []}}\n', encoding="utf-8")
    original = settings.read_bytes()
    host = repo / _HOSTS[scope]
    # Another spelling is refused on any disk: on one that ignores case it
    # opens the settings file itself.
    host.symlink_to(target)
    before = tree(tmp_path)
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)

    with pytest.raises(ValueError, match="a file vox writes") as raised:
        if action == "enable":
            enablement.enable()
        else:
            enablement.disable()

    assert repr(host.name) in str(raised.value)
    assert settings.read_bytes() == original
    assert tree(tmp_path) == before


@pytest.mark.parametrize("target", [".git/info/exclude", ".git/INFO/Exclude"])
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_a_local_host_linked_to_gits_exclude_file_is_refused(
    tmp_path: Path, target: str, action: str
) -> None:
    """Local enable and disable add ignore rules to git's own exclude file."""
    repo = _repo(tmp_path)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("# personal rules\n", encoding="utf-8")
    original = exclude.read_bytes()
    host = repo / _HOSTS["local"]
    host.symlink_to(target)
    before = tree(tmp_path)
    enablement = RepoEnablements(repo, INSTALLERS).scoped("local")

    with pytest.raises(ValueError, match="a file vox writes") as raised:
        if action == "enable":
            enablement.enable()
        else:
            enablement.disable()

    assert repr(host.name) in str(raised.value)
    assert exclude.read_bytes() == original
    assert tree(tmp_path) == before


def _index_as(repo: Path, file: Path, spelled: str) -> None:
    """Commit *file*'s bytes to the index under the path *spelled*."""
    blob = git(repo, "hash-object", "-w", str(file)).strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{spelled}")
    git(repo, "commit", "--quiet", "-m", f"track {spelled}")


def test_local_disable_keeps_a_marker_tracked_under_a_parent_of_another_case(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    marker = repo / ".punt-labs" / "local" / "vox" / "enabled"
    _index_as(repo, marker, ".punt-labs/LOCAL/vox/enabled")
    before = tree(tmp_path)

    with pytest.raises(ValueError, match="is tracked in git"):
        RepoEnablements(repo, INSTALLERS).scoped("local").disable()

    assert tree(tmp_path) == before


def test_local_disable_keeps_a_marker_renamed_by_case_and_not_staged(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    marker = repo / ".punt-labs" / "local" / "vox" / "enabled"
    _index_as(repo, marker, ".punt-labs/local/vox/Enabled")
    # The index says Enabled while the disk entry is spelled enabled: where
    # the disk ignores case, a case-only rename that is not staged; where it
    # does not, a tracked case variant, which is refused all the same.
    before = tree(tmp_path)

    with pytest.raises(ValueError, match="is tracked in git"):
        RepoEnablements(repo, INSTALLERS).scoped("local").disable()

    assert tree(tmp_path) == before


def test_local_disable_keeps_a_tracked_case_variant_whatever_git_says_of_case(
    tmp_path: Path,
) -> None:
    """core.ignorecase describes the repository's config, not the disk."""
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    marker = repo / ".punt-labs" / "local" / "vox" / "enabled"
    git(repo, "config", "core.ignorecase", "false")
    _index_as(repo, marker, ".PUNT-LABS/local/vox/enabled")
    before = tree(tmp_path)

    with pytest.raises(ValueError, match="is tracked in git"):
        RepoEnablements(repo, INSTALLERS).scoped("local").disable()

    assert tree(tmp_path) == before


@pytest.mark.parametrize("linked", [".punt-labs/local", ".punt-labs/local/vox"])
def test_project_enable_takes_no_lock_through_a_linked_local_directory(
    tmp_path: Path, linked: str
) -> None:
    """The gitignore lock lives under the local zone; a link there leads out."""
    repo = _repo(tmp_path)
    # The baseline's own write left its lock there; it is untracked scratch.
    shutil.rmtree(repo / ".punt-labs")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = repo / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    before = tree(repo)

    with pytest.raises(ValueError, match=r"gitignore\.lock"):
        RepoEnablements(repo, INSTALLERS).scoped("project").enable()

    assert list(outside.iterdir()) == []
    assert tree(repo) == before


def _link_into_outside(repo: Path, outside: Path, linked: str) -> None:
    """Make *linked* in *repo* a symlink that leads into *outside*."""
    link = repo / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    if linked.endswith(("settings.json", "settings.local.json")):
        (outside / link.name).write_text("{}\n", encoding="utf-8")
        link.symlink_to(outside / link.name)
    else:
        link.symlink_to(outside, target_is_directory=True)


_SETTINGS: dict[str, str] = {
    "project": ".claude/settings.json",
    "local": ".claude/settings.local.json",
}


@pytest.mark.parametrize("scope", _SCOPES)
@pytest.mark.parametrize("action", ["enable", "disable"])
@pytest.mark.parametrize("linked", [".punt-labs", ".claude", "settings"])
def test_a_vox_path_linked_out_of_the_repo_is_refused_before_any_write(
    tmp_path: Path, scope: EnablementScope, action: str, linked: str
) -> None:
    """Every path enable or disable writes is checked before the first write.

    A refusal leaves the repository byte-identical and takes no lock: the
    outside directory gains no ``local/vox/gitignore.lock`` and no other file.
    """
    repo = _repo(tmp_path)
    # The baseline's own write left its lock there; it is untracked scratch.
    shutil.rmtree(repo / ".punt-labs")
    outside = tmp_path / "outside"
    outside.mkdir()
    _link_into_outside(
        repo, outside, _SETTINGS[scope] if linked == "settings" else linked
    )
    before = tree(tmp_path)
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)

    if (scope, action, linked) == ("local", "disable", ".claude"):
        # Personal disable rewrites settings only when the file is there: with
        # nothing behind the link there is nothing to write through it.
        getattr(enablement, action)()
        marker = repo / ".punt-labs/local/vox/disabled"
        assert marker.is_file() and not marker.is_symlink()
        before.update(
            {
                "repo/.punt-labs": "dir",
                "repo/.punt-labs/local": "dir",
                "repo/.punt-labs/local/vox": "dir",
                "repo/.punt-labs/local/vox/disabled": marker.read_bytes(),
            }
        )
    else:
        with pytest.raises(ValueError):
            getattr(enablement, action)()

    assert tree(tmp_path) == before
    assert not (outside / "local" / "vox" / "gitignore.lock").exists()


def test_project_enable_refuses_a_linked_gitignore_before_any_write(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    shutil.rmtree(repo / ".punt-labs")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ignore").write_text("keep\n", encoding="utf-8")
    (repo / ".gitignore").unlink()
    (repo / ".gitignore").symlink_to(outside / "ignore")
    before = tree(tmp_path)

    with pytest.raises(ValueError):
        RepoEnablements(repo, INSTALLERS).scoped("project").enable()

    assert tree(tmp_path) == before


def test_local_enable_over_project_enable_refuses_linked_settings(
    tmp_path: Path,
) -> None:
    """The personal installation must not write through a linked directory."""
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    disabled = repo / ".punt-labs" / "local" / "vox" / "disabled"
    assert disabled.exists()
    outside = tmp_path / "outside"
    shutil.move(repo / ".claude", outside)
    (repo / ".claude").symlink_to(outside, target_is_directory=True)

    before = tree(tmp_path)
    with pytest.raises(ValueError):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    assert tree(tmp_path) == before
    assert disabled.exists()


@pytest.mark.parametrize("scope", _SCOPES)
@pytest.mark.parametrize("beside", ["host", "settings"])
def test_a_linked_lock_file_is_refused_before_any_write(
    tmp_path: Path, scope: EnablementScope, beside: str
) -> None:
    """A lock that is a link would abort enable half way, after files changed."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "lock").write_text("", encoding="utf-8")
    if beside == "host":
        link = repo / f".{_HOSTS[scope]}.punt-import.lock"
    else:
        (repo / ".claude").mkdir()
        link = repo / ".claude" / f".{Path(_SETTINGS[scope]).name}.punt-import.lock"
    link.symlink_to(outside / "lock")
    before = tree(tmp_path)

    with pytest.raises(ValueError):
        RepoEnablements(repo, INSTALLERS).scoped(scope).enable()

    assert tree(tmp_path) == before

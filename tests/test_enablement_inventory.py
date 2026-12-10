"""Enable persists the vendored inventory and replaces only what it lists.

After ``vox enable`` the scope's subtree holds ``.vendored-manifest``, the list
of files vox ships there -- the guide and the inventory itself. A refresh
rewrites what the inventory lists and removes what the previous one listed and
the current one does not. Configuration, local data and markers are never
listed, overwritten or pruned. With no previous inventory, a differing file is
replaced with a warning naming it; once an inventory exists, an occupied path it
does not list is a collision that refuses before any file changes.
"""

from __future__ import annotations

import os
import stat
import threading
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import init_repo
from _vox_repos import init_repo_with_baseline

from punt_vox.deposited_files import DepositedGuide
from punt_vox.enablement import RepoEnablement
from punt_vox.seed_notices import SeedNotices

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement_state import EnablementScope

_SUBTREES: tuple[tuple[EnablementScope, str], ...] = (
    ("project", ".punt-labs/vox"),
    ("local", ".punt-labs/local/vox"),
)
_MANIFEST = ".vendored-manifest"
_SHIPPED = ".vendored-manifest\nCLAUDE.md\n"


def _repo(tmp_path: Path) -> Path:
    """Return a git repository one level below *tmp_path*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    return init_repo_with_baseline(repo)


def _snapshot(root: Path) -> dict[str, bytes]:
    """Return every regular file under *root* (outside ``.git``) and its bytes."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if ".git" not in path.relative_to(root).parts
        and path.is_file()
        and not path.is_symlink()
    }


def _packaged_guide(tmp_path: Path) -> bytes:
    """Return the bytes ``enable`` deposits as the guide."""
    probe = tmp_path / "probe"
    guide = DepositedGuide(probe / "CLAUDE.md", probe)
    guide.deposit()
    return guide.path.read_bytes()


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_enable_deposits_the_inventory_listing_the_guide_and_itself(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)

    RepoEnablement.for_repo(repo, scope=scope).enable()

    inventory = repo / subtree / _MANIFEST
    assert inventory.read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_enable_twice_rewrites_nothing(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    inventory = repo / subtree / _MANIFEST
    before = _snapshot(repo)
    stamp = inventory.stat().st_mtime_ns

    enablement.enable(refresh=True)

    assert _snapshot(repo) == before
    assert inventory.stat().st_mtime_ns == stamp


def _with_configuration(directory: Path) -> dict[str, bytes]:
    """Write vox's configuration and a ``call/`` record into *directory*."""
    config = {
        name: f"# {name}\nprovider: say\n".encode()
        for name in ("vox.md", "vox.local.md")
    }
    for name, data in config.items():
        (directory / name).write_bytes(data)
    (directory / "call").mkdir(exist_ok=True)
    (directory / "call" / "log.md").write_bytes(b"# call\n")
    return {**config, "call/log.md": b"# call\n"}


def _contents(directory: Path, names: dict[str, bytes]) -> dict[str, bytes]:
    return {name: (directory / name).read_bytes() for name in names}


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_refresh_never_lists_or_touches_configuration(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    config = _with_configuration(directory)

    enablement.enable(refresh=True)

    assert _contents(directory, config) == config
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize(
    "entry", ["vox.md", "VOX.md", "Vox.Local.md", "CALL", "Call", "di\u017fabled"]
)
def test_an_inventory_claiming_vox_state_is_refused_in_any_case(
    tmp_path: Path, scope: EnablementScope, subtree: str, entry: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    config = _with_configuration(directory)
    (directory / _MANIFEST).write_text(f"{_SHIPPED}{entry}\n", encoding="utf-8")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="which is vox's own state") as raised:
        enablement.enable(refresh=True)

    assert repr(entry) in str(raised.value)
    assert _contents(directory, config) == config
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_refresh_refuses_a_symlink_at_a_prune_path(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    (directory / "retired.md").symlink_to("vox.md")
    (directory / "vox.md").write_bytes(b"# vox.md\n")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}retired.md\n", encoding="utf-8")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="symlink") as raised:
        enablement.enable(refresh=True)

    assert str(directory / "retired.md") in str(raised.value)
    assert (directory / "retired.md").is_symlink()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_refresh_prunes_a_path_only_the_previous_inventory_listed(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    (directory / "retired.md").write_text("# retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}retired.md\n", encoding="utf-8")

    enablement.enable(refresh=True)

    assert not (directory / "retired.md").exists()
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_plain_enable_prunes_nothing(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    (directory / "retired.md").write_text("# retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}retired.md\n", encoding="utf-8")
    before = _snapshot(repo)

    enablement.enable()

    assert _snapshot(repo) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_bootstrap_refresh_warns_by_name_for_a_differing_guide(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    guide = repo / subtree / "CLAUDE.md"
    (repo / subtree / _MANIFEST).unlink()
    guide.write_text("# an older guide\n", encoding="utf-8")

    with SeedNotices.collected() as notices:
        enablement.enable(refresh=True)

    assert notices == [f"replacing {guide}, which differs from the shipped copy"]
    assert guide.read_bytes() == _packaged_guide(tmp_path)
    assert (repo / subtree / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_bootstrap_with_an_identical_guide_warns_nothing(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    (repo / subtree / _MANIFEST).unlink()

    with SeedNotices.collected() as notices:
        enablement.enable(refresh=True)

    assert notices == []
    assert (repo / subtree / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize("refresh", [False, True])
def test_an_occupied_path_the_inventory_does_not_list_is_a_collision(
    tmp_path: Path, scope: EnablementScope, subtree: str, refresh: bool
) -> None:
    repo = _repo(tmp_path)
    directory = repo / subtree
    directory.mkdir(parents=True, exist_ok=True)
    (directory / _MANIFEST).write_text(f"{_MANIFEST}\n", encoding="utf-8")
    (directory / "CLAUDE.md").write_text("# someone else's\n", encoding="utf-8")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="collision") as raised:
        RepoEnablement.for_repo(repo, scope=scope).enable(refresh=refresh)

    assert _snapshot(tmp_path) == before
    assert str(directory / "CLAUDE.md") in str(raised.value)
    assert str(directory / _MANIFEST) in str(raised.value)


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize("entry", ["../victim.txt", "sub/file.md", "..", "."])
def test_an_inventory_naming_a_path_outside_the_subtree_is_refused(
    tmp_path: Path, scope: EnablementScope, subtree: str, entry: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    (repo / "victim.txt").write_text("# victim\n", encoding="utf-8")
    (repo / subtree / _MANIFEST).write_text(f"{_SHIPPED}{entry}\n", encoding="utf-8")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="not a file name in"):
        enablement.enable(refresh=True)

    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_purge_removes_the_inventory(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()

    enablement.purge()

    assert not (repo / subtree / _MANIFEST).exists()


def _tree(root: Path) -> dict[str, object]:
    """Return every path under *root* (outside ``.git``): file bytes or its kind."""
    entries: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink():
            entries[str(relative)] = ("link", str(path.readlink()))
        elif stat.S_ISFIFO(path.stat().st_mode):
            entries[str(relative)] = "fifo"
        elif path.is_dir():
            entries[str(relative)] = "dir"
        else:
            entries[str(relative)] = path.read_bytes()
    return entries


def _fresh(tmp_path: Path, subtree: str) -> tuple[Path, Path]:
    """Return a fresh repo with no gitignore baseline, and its subtree path."""
    repo = init_repo(tmp_path / "repo")
    directory = repo / subtree
    directory.mkdir(parents=True)
    return repo, directory


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize("name", [_MANIFEST, "CLAUDE.md"])
def test_a_directory_at_a_vendored_path_is_refused_before_any_write(
    tmp_path: Path, scope: EnablementScope, subtree: str, refresh: bool, name: str
) -> None:
    repo, directory = _fresh(tmp_path, subtree)
    (directory / name).mkdir()
    (directory / name / "x").write_text("x", encoding="utf-8")
    before = _tree(tmp_path)

    with pytest.raises(ValueError, match="not a regular file") as raised:
        RepoEnablement.for_repo(repo, scope=scope).enable(refresh=refresh)

    assert str(directory / name) in str(raised.value)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_a_fifo_at_the_inventory_is_refused_without_blocking(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo, directory = _fresh(tmp_path, subtree)
    os.mkfifo(directory / _MANIFEST)
    before = _tree(tmp_path)
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            RepoEnablement.for_repo(repo, scope=scope).enable(refresh=True)
        except (OSError, ValueError) as exc:
            outcome.append(exc)
        else:
            outcome.append(None)

    # A daemon thread: if the open blocks, the test fails instead of hanging.
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=20)

    assert not worker.is_alive(), "enable blocked opening the FIFO"
    assert isinstance(outcome[0], ValueError)
    assert "not a regular file" in str(outcome[0])
    assert _tree(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize("entry", ["gitignore.lock", "vox.md.lock", "X.LOCK"])
def test_an_inventory_listing_a_lock_file_is_refused(
    tmp_path: Path, scope: EnablementScope, subtree: str, entry: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    directory = repo / subtree
    (directory / entry).write_bytes(b"")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}{entry}\n", encoding="utf-8")
    before = _tree(tmp_path)

    with pytest.raises(ValueError, match="lock file") as raised:
        enablement.enable(refresh=True)

    assert repr(entry) in str(raised.value)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
def test_an_inventory_listing_an_overlong_name_is_refused(
    tmp_path: Path, scope: EnablementScope, subtree: str
) -> None:
    repo = _repo(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    enablement.enable()
    inventory = repo / subtree / _MANIFEST
    inventory.write_text(f"{_SHIPPED}{'a' * 256}\n", encoding="utf-8")
    before = _tree(tmp_path)

    with pytest.raises(ValueError, match="longer than 255 bytes") as raised:
        enablement.enable(refresh=True)

    assert repr(str(inventory)) in str(raised.value)
    assert _tree(tmp_path) == before


_HOSTS: dict[str, str] = {"project": "CLAUDE.md", "local": "CLAUDE.local.md"}


@pytest.mark.parametrize("scope", ["project", "local"])
@pytest.mark.parametrize("subtree", [".punt-labs/vox", ".punt-labs/local/vox"])
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_a_host_linked_into_a_vox_subtree_is_refused_before_any_write(
    tmp_path: Path, scope: EnablementScope, subtree: str, action: str
) -> None:
    repo = init_repo(tmp_path / "repo")
    host = repo / _HOSTS[scope]
    host.symlink_to(f"{subtree}/CLAUDE.md")
    before = _tree(tmp_path)
    enablement = RepoEnablement.for_repo(repo, scope=scope)

    with pytest.raises(ValueError, match="links into vox's own directory") as raised:
        if action == "enable":
            enablement.enable()
        else:
            enablement.disable()

    assert repr(host.name) in str(raised.value)
    assert str(raised.value).endswith(
        f"replace the link with a regular file, then run {action} again"
    )
    assert _tree(tmp_path) == before


def _break_settings(enablement: RepoEnablement, host: Path) -> Path:
    """Write settings JSON that does not parse; return its path."""
    del host
    path = enablement.settings_path
    path.parent.mkdir(exist_ok=True)
    path.write_text('{"permissions": {', encoding="utf-8")
    return path


def _open_fence(enablement: RepoEnablement, host: Path) -> Path:
    """End *host* inside an unclosed fence; return its path."""
    del enablement
    host.write_text("# notes\n```sh\nmake check\n", encoding="utf-8")
    return host


_REFUSALS = {
    "settings": (_break_settings, "is not valid JSON"),
    "fence": (_open_fence, "ends inside an unclosed code fence"),
}


def _with_retired_file(repo: Path, scope: EnablementScope, subtree: str) -> None:
    """Enable once, then list a retired file and drift the guide."""
    RepoEnablement.for_repo(repo, scope=scope).enable()
    directory = repo / subtree
    (directory / "old.md").write_text("retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")
    (directory / "CLAUDE.md").write_text("# drifted\n", encoding="utf-8")


@pytest.mark.parametrize(("scope", "subtree"), _SUBTREES)
@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize("enabled_before", [False, True])
@pytest.mark.parametrize("refusal", sorted(_REFUSALS))
def test_a_refused_settings_or_host_edit_changes_no_file(
    tmp_path: Path,
    scope: EnablementScope,
    subtree: str,
    refresh: bool,
    enabled_before: bool,
    refusal: str,
) -> None:
    repo = _repo(tmp_path)
    if enabled_before:
        _with_retired_file(repo, scope, subtree)
    enablement = RepoEnablement.for_repo(repo, scope=scope)
    breaker, message = _REFUSALS[refusal]
    broken = breaker(enablement, repo / _HOSTS[scope])
    before = _tree(tmp_path)

    with pytest.raises(ValueError, match=message) as raised:
        enablement.enable(refresh=refresh)

    assert str(broken) in str(raised.value)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("scope", ["project", "local"])
def test_disable_through_a_link_outside_the_repo_names_the_way_out(
    tmp_path: Path, scope: EnablementScope
) -> None:
    repo = init_repo(tmp_path / "repo")
    outside = tmp_path / "elsewhere.md"
    outside.write_text("# not the repo's\n", encoding="utf-8")
    (repo / _HOSTS[scope]).symlink_to(outside)
    before = _tree(tmp_path)

    with pytest.raises(ValueError, match="links outside its directory") as raised:
        RepoEnablement.for_repo(repo, scope=scope).disable()

    assert str(raised.value).endswith(
        "; replace the link with a regular file, then run disable again"
    )
    assert _tree(tmp_path) == before

"""``RepoEnablement.refresh_blocker`` agrees with what ``enable --refresh`` does."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from punt_vox.enablement import RepoEnablement
from punt_vox.refresh_blocker import BlockerReason, RefreshBlocker

if TYPE_CHECKING:
    from pathlib import Path

_LOCAL_LINE = "@.punt-labs/local/vox/CLAUDE.md"
_MANIFEST = ".vendored-manifest"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _project(repo: Path) -> RepoEnablement:
    """Return a project-scope enablement of a freshly enabled real repository."""
    _git(repo, "init", "-q")
    enablement = RepoEnablement.for_repo(repo, scope="project")
    enablement.enable()
    return enablement


def _personal(repo: Path) -> RepoEnablement:
    """Return a personal-scope enablement of a freshly enabled real repository."""
    _git(repo, "init", "-q")
    enablement = RepoEnablement.for_repo(repo, scope="local")
    enablement.enable()
    return enablement


def _refused(enablement: RepoEnablement) -> bool:
    """Return whether a real refresh refuses, as the command would."""
    try:
        enablement.enable(refresh=True)
    except (ValueError, OSError):
        return True
    return False


def _reason(enablement: RepoEnablement) -> BlockerReason:
    blocker = enablement.refresh_blocker()
    assert blocker is not None
    return blocker.reason


def test_an_enabled_repository_has_no_blocker_and_the_refresh_goes_through(
    tmp_path: Path,
) -> None:
    enablement = _project(tmp_path)
    assert enablement.refresh_blocker() is None
    assert not _refused(enablement)


def test_an_opted_out_repository_is_blocked(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    (tmp_path / ".punt-labs" / "vox" / "opt-out").write_text("", encoding="utf-8")
    assert _reason(enablement) is BlockerReason.OPTED_OUT
    assert _refused(enablement)


def test_a_symlinked_guide_is_blocked(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    guide = tmp_path / ".punt-labs" / "vox" / "CLAUDE.md"
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text("x\n", encoding="utf-8")
    guide.unlink()
    guide.symlink_to(elsewhere)
    assert _reason(enablement) is BlockerReason.GUIDE_PATH
    assert _refused(enablement)


def test_a_symlinked_guide_directory_is_blocked(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    shared = tmp_path / ".punt-labs" / "vox"
    moved = tmp_path / "moved"
    shared.rename(moved)
    shared.symlink_to(moved)
    assert _reason(enablement) in {
        BlockerReason.LINKED_PATH,
        BlockerReason.UNWRITABLE_MARKER,
    }
    assert _refused(enablement)


def test_a_guide_the_inventory_does_not_list_is_not_owned(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    shared = tmp_path / ".punt-labs" / "vox"
    (shared / _MANIFEST).write_text(f"{_MANIFEST}\n", encoding="utf-8")
    assert _reason(enablement) is BlockerReason.NOT_OWNED
    assert _refused(enablement)


def test_a_host_link_leaving_the_repository_is_blocked(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("# elsewhere\n", encoding="utf-8")
    host = tmp_path / "CLAUDE.md"
    host.unlink()
    host.symlink_to(outside)
    assert _reason(enablement) is BlockerReason.HOST_LINK
    assert _refused(enablement)


def test_an_undecodable_host_is_blocked_with_its_cause(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(b"\xff\xfe not utf-8\n")
    blocker = enablement.refresh_blocker()
    assert blocker == RefreshBlocker(BlockerReason.HOST_UNREADABLE, "not valid utf-8")
    assert _refused(enablement)


def test_a_host_ending_inside_a_fence_without_the_line_is_blocked(
    tmp_path: Path,
) -> None:
    enablement = _project(tmp_path)
    (tmp_path / "CLAUDE.md").write_text("```\nopen\n", encoding="utf-8")
    assert _reason(enablement) is BlockerReason.HOST_FENCE
    assert _refused(enablement)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
def test_an_unsearchable_directory_is_blocked_by_its_os_cause(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    claude_dir = tmp_path / ".claude"
    claude_dir.chmod(0o000)
    try:
        blocker = enablement.refresh_blocker()
    finally:
        claude_dir.chmod(0o700)
    assert blocker == RefreshBlocker(BlockerReason.UNREACHABLE, "permission denied")


def test_a_personal_scope_under_the_project_scope_is_blocked(tmp_path: Path) -> None:
    _project(tmp_path)
    local = RepoEnablement.for_repo(tmp_path, scope="local")
    assert _reason(local) is BlockerReason.MANAGED_IN_PROJECT
    with pytest.raises(ValueError, match="managed in project scope"):
        local.enable(refresh=True)


def test_a_tracked_personal_host_is_blocked(tmp_path: Path) -> None:
    enablement = _personal(tmp_path)
    _git(tmp_path, "add", "-f", "CLAUDE.local.md")
    assert _reason(enablement) is BlockerReason.PERSONAL_TARGET
    assert _refused(enablement)


def test_a_personal_scope_that_can_refresh_has_no_blocker(tmp_path: Path) -> None:
    enablement = _personal(tmp_path)
    assert enablement.refresh_blocker() is None
    assert not _refused(enablement)


def test_the_blocker_names_no_path(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(b"\xff\xfe not utf-8\n")
    blocker = enablement.refresh_blocker()
    assert blocker is not None
    assert str(tmp_path) not in str(blocker)


def test_personal_disable_drops_the_scope_the_blocker_points_to(
    tmp_path: Path,
) -> None:
    local = _personal(tmp_path)
    RepoEnablement.for_repo(tmp_path, scope="project").enable()
    # The command the blocker's wording names must be one that works.
    assert "vox disable --scope local" in str(local.refresh_blocker())
    local.disable()
    host = tmp_path / "CLAUDE.local.md"
    assert not (tmp_path / ".punt-labs" / "local" / "vox" / "enabled").exists()
    assert _LOCAL_LINE not in host.read_text(encoding="utf-8")

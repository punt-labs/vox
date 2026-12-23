"""``RepoEnablement.refresh_blocker`` agrees with what ``enable --refresh`` does."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest
from _host_tools import GIT
from _installers import INSTALLERS

from punt_vox.core.enablement_state import EnablementState
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.refresh_blocker import BlockerReason, RefreshBlocker

if TYPE_CHECKING:
    from pathlib import Path

_LOCAL_LINE = "@.punt-labs/local/vox/CLAUDE.md"
_MANIFEST = ".vendored-manifest"


def _git(repo: Path, *args: str) -> None:
    subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True)


def _project(repo: Path) -> RepoEnablement:
    """Return a project-scope enablement of a freshly enabled real repository."""
    _git(repo, "init", "-q")
    enablement = RepoEnablements(repo, INSTALLERS).scoped("project")
    enablement.enable()
    return enablement


def _personal(repo: Path) -> RepoEnablement:
    """Return a personal-scope enablement of a freshly enabled real repository."""
    _git(repo, "init", "-q")
    enablement = RepoEnablements(repo, INSTALLERS).scoped("local")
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
    # Containment was not established, so the host stays unread (contained False).
    assert blocker == RefreshBlocker(
        BlockerReason.UNREACHABLE, "permission denied", contained=False
    )


def test_a_personal_scope_under_the_project_scope_is_blocked(tmp_path: Path) -> None:
    _project(tmp_path)
    local = RepoEnablements(tmp_path, INSTALLERS).scoped("local")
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


def test_the_by_hand_remedy_drops_the_personal_scope_and_keeps_vox_on(
    tmp_path: Path,
) -> None:
    local = _personal(tmp_path)
    RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable()
    said = str(local.refresh_blocker())
    assert ".punt-labs/local/vox/enabled" in said
    assert "CLAUDE.local.md" in said
    # Do exactly what the wording says, and nothing else.
    (tmp_path / ".punt-labs" / "local" / "vox" / "enabled").unlink()
    host = tmp_path / "CLAUDE.local.md"
    kept = host.read_text(encoding="utf-8").splitlines()
    host.write_text(
        "".join(f"{ln}\n" for ln in kept if ln != _LOCAL_LINE), encoding="utf-8"
    )
    state = EnablementState.resolve(tmp_path)
    assert (state.on, state.status) == (True, "enabled_project")
    assert EnablementState.audited_scopes(tmp_path) == ("project",)


def test_personal_disable_would_turn_vox_off_so_the_blocker_does_not_name_it(
    tmp_path: Path,
) -> None:
    local = _personal(tmp_path)
    RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable()
    assert "vox disable" not in str(local.refresh_blocker())
    local.disable()
    assert EnablementState.resolve(tmp_path).on is False


def test_a_host_link_is_found_before_the_scope_is_judged(tmp_path: Path) -> None:
    _project(tmp_path)
    local = RepoEnablements(tmp_path, INSTALLERS).scoped("local")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text(f"{_LOCAL_LINE}\n", encoding="utf-8")
    (tmp_path / "CLAUDE.local.md").symlink_to(outside)
    blocker = local.refresh_blocker()
    assert blocker is not None
    assert (blocker.reason, blocker.contained) == (BlockerReason.HOST_LINK, False)


def test_a_host_link_is_found_before_an_opt_out(tmp_path: Path) -> None:
    enablement = _project(tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("# elsewhere\n", encoding="utf-8")
    host = tmp_path / "CLAUDE.md"
    host.unlink()
    host.symlink_to(outside)
    (tmp_path / ".punt-labs" / "vox" / "opt-out").write_text("", encoding="utf-8")
    assert _reason(enablement) is BlockerReason.HOST_LINK


def test_a_blocker_past_the_containment_check_says_the_host_is_contained(
    tmp_path: Path,
) -> None:
    enablement = _project(tmp_path)
    (tmp_path / ".punt-labs" / "vox" / "opt-out").write_text("", encoding="utf-8")
    blocker = enablement.refresh_blocker()
    assert blocker is not None
    assert blocker.contained is True


def test_a_directory_at_a_lock_path_blocks_before_the_deposit_is_applied(
    tmp_path: Path,
) -> None:
    enablement = _project(tmp_path)
    guide = tmp_path / ".punt-labs" / "vox" / "CLAUDE.md"
    guide.write_text("a stale guide\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("# rules\n", encoding="utf-8")
    lock = enablement.import_writer.lock_path
    lock.unlink(missing_ok=True)
    lock.mkdir()
    assert enablement.refresh_blocker() is not None
    assert _refused(enablement)
    # The refusal came before the deposit, so nothing was half-applied.
    assert guide.read_text(encoding="utf-8") == "a stale guide\n"


@pytest.mark.parametrize(
    "inventory",
    [b"\xff\xfe\n", b"../outside\n"],
    ids=["invalid-utf-8", "forbidden-entry"],
)
def test_a_corrupt_inventory_is_named_as_the_inventory(
    tmp_path: Path, inventory: bytes
) -> None:
    enablement = _project(tmp_path)
    (tmp_path / ".punt-labs" / "vox" / _MANIFEST).write_bytes(inventory)
    blocker = enablement.refresh_blocker()
    assert blocker is not None
    assert blocker.reason is BlockerReason.INVENTORY
    assert "inventory" in str(blocker)
    assert _refused(enablement)


def test_a_gitignore_negation_that_exposes_a_personal_file_blocks(
    tmp_path: Path,
) -> None:
    enablement = _personal(tmp_path)
    (tmp_path / ".gitignore").write_text("!CLAUDE.local.md\n", encoding="utf-8")
    assert _reason(enablement) is BlockerReason.PERSONAL_TARGET
    assert _refused(enablement)


def test_an_exclude_file_negation_that_a_standard_rule_outranks_does_not_block(
    tmp_path: Path,
) -> None:
    enablement = _personal(tmp_path)
    exclude = tmp_path / ".git" / "info" / "exclude"
    kept = exclude.read_text(encoding="utf-8")
    exclude.write_text(f"!CLAUDE.local.md\n{kept}", encoding="utf-8")
    assert enablement.refresh_blocker() is None
    assert not _refused(enablement)

"""Tests for :class:`punt_vox.setup.vendored_subtree.VendoredSubtree` and its deposit.

Each test plans and applies a deposit in a real directory: ``plan`` writes
nothing, and ``apply`` writes the guide, removes what is no longer shipped, and
writes the inventory last, listing every file it wrote.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.setup.deposited_files import DepositedGuide
from punt_vox.setup.vendored_subtree import VendoredSubtree

_MANIFEST = ".vendored-manifest"
_SHIPPED = ".vendored-manifest\nCLAUDE.md\n"


def _subtree(tmp_path: Path) -> tuple[VendoredSubtree, Path]:
    """Return the subtree of ``<tmp_path>/vox`` and that directory."""
    directory = tmp_path / "vox"
    directory.mkdir()
    return DepositedGuide(directory / "CLAUDE.md", tmp_path).subtree(), directory


def _packaged(tmp_path: Path) -> bytes:
    """Return the bytes a deposit writes as the guide."""
    probe = tmp_path / "probe"
    guide = DepositedGuide(probe / "CLAUDE.md", probe)
    guide.deposit()
    return guide.path.read_bytes()


def _files(directory: Path) -> dict[str, bytes]:
    """Return every regular file in *directory* and its bytes."""
    return {
        path.name: path.read_bytes()
        for path in sorted(directory.iterdir())
        if path.is_file()
    }


def _is_case_insensitive(directory: Path) -> bool:
    """Return whether *directory* is on a filesystem that ignores case."""
    probe = directory / "Case-Probe"
    probe.write_bytes(b"")
    try:
        return (directory / "case-probe").exists()
    finally:
        probe.unlink()


def test_plan_writes_nothing(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)

    subtree.plan(refresh=True)

    assert list(directory.iterdir()) == []


def test_a_fresh_deposit_writes_the_guide_and_the_shipped_inventory(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)

    subtree.plan(refresh=False).apply()

    assert _files(directory) == {
        _MANIFEST: _SHIPPED.encode(),
        "CLAUDE.md": _packaged(tmp_path),
    }


def test_paths_names_the_guide_the_inventory_and_each_prune(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    (directory / "old.md").write_text("retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")

    paths = subtree.plan(refresh=True).paths

    assert set(paths) == {
        directory / "CLAUDE.md",
        directory / _MANIFEST,
        directory / "old.md",
    }


def test_plain_bootstrap_keeps_a_differing_guide_and_says_refresh_replaces_it(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)
    guide = directory / "CLAUDE.md"
    guide.write_text("# written by hand\n", encoding="utf-8")

    with SeedNotices.collected() as notices:
        subtree.plan(refresh=False).apply()

    assert notices == [
        f"{guide} differs from the shipped copy; `vox enable --refresh` will replace it"
    ]
    assert guide.read_text(encoding="utf-8") == "# written by hand\n"
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


def test_refresh_bootstrap_replaces_a_differing_guide_naming_it(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)
    guide = directory / "CLAUDE.md"
    guide.write_text("# written by hand\n", encoding="utf-8")

    with SeedNotices.collected() as notices:
        subtree.plan(refresh=True).apply()

    assert notices == [f"replacing {guide}, which differs from the shipped copy"]
    assert guide.read_bytes() == _packaged(tmp_path)


def test_a_failed_prune_keeps_the_retired_name_listed_for_the_next_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    retired = directory / "old.md"
    retired.write_text("retired\n", encoding="utf-8")
    listed = f"{_SHIPPED}old.md\n"
    (directory / _MANIFEST).write_text(listed, encoding="utf-8")
    unlink = PinnedDirectory.unlink

    def refuse_retired(self: PinnedDirectory, name: str) -> None:
        if name == retired.name:
            raise PermissionError(1, "Operation not permitted", name)
        unlink(self, name)

    with monkeypatch.context() as patched:
        patched.setattr(PinnedDirectory, "unlink", refuse_retired)
        with pytest.raises(PermissionError):
            subtree.plan(refresh=True).apply()

    assert (directory / _MANIFEST).read_text(encoding="utf-8") == listed
    subtree.plan(refresh=True).apply()
    assert not retired.exists()
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


@pytest.mark.parametrize("listed", ["", "old.md\n"])
def test_a_restored_guide_is_listed_in_the_inventory_written_with_it(
    tmp_path: Path, listed: str
) -> None:
    subtree, directory = _subtree(tmp_path)
    (directory / _MANIFEST).write_text(f"{_MANIFEST}\n{listed}", encoding="utf-8")

    subtree.plan(refresh=False).apply()

    assert (directory / "CLAUDE.md").read_bytes() == _packaged(tmp_path)
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == (
        f"{_SHIPPED}{listed}"
    )
    subtree.plan(refresh=False).apply()


def test_plain_enable_leaves_an_inventory_it_has_nothing_to_add_to(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    # Unsorted, as a hand edit might leave it: plain enable must not rewrite it.
    unsorted = "old.md\nCLAUDE.md\n.vendored-manifest\n"
    (directory / _MANIFEST).write_text(unsorted, encoding="utf-8")

    subtree.plan(refresh=False).apply()

    assert (directory / _MANIFEST).read_text(encoding="utf-8") == unsorted


@pytest.mark.parametrize("name", [_MANIFEST, "CLAUDE.md"])
def test_a_refresh_never_writes_through_a_hard_link(tmp_path: Path, name: str) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    (directory / "old.md").write_text("retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")
    (directory / "CLAUDE.md").write_text("# drifted\n", encoding="utf-8")
    other = tmp_path / "other.txt"
    other.hardlink_to(directory / name)
    before = other.read_bytes()

    subtree.plan(refresh=True).apply()

    assert other.read_bytes() == before
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED
    assert (directory / "CLAUDE.md").read_bytes() == _packaged(tmp_path)


@pytest.mark.parametrize("refresh", [False, True])
def test_an_inventory_listing_another_case_does_not_own_the_guide(
    tmp_path: Path, refresh: bool
) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    (directory / _MANIFEST).write_text(f"{_MANIFEST}\nclaude.md\n", encoding="utf-8")

    with pytest.raises(ValueError, match="collision"):
        subtree.plan(refresh=refresh)


def test_a_dropped_case_alias_of_the_guide_is_never_removed(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    guide = directory / "CLAUDE.md"
    alias = directory / "claude.md"
    folds = _is_case_insensitive(directory)
    if not folds:
        alias.write_text("a separate retired file\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}claude.md\n", encoding="utf-8")

    subtree.plan(refresh=True).apply()

    assert guide.read_bytes() == _packaged(tmp_path)
    # On a case-insensitive disk the alias is the guide itself and is kept; on
    # a case-sensitive one it is a separate retired file and is removed.
    assert alias.exists() is folds


def test_a_refresh_keeps_the_guide_and_inventory_modes(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    guide = directory / "CLAUDE.md"
    inventory = directory / _MANIFEST
    guide.write_text("# drifted\n", encoding="utf-8")
    inventory.write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")
    guide.chmod(0o600)
    inventory.chmod(0o600)

    subtree.plan(refresh=True).apply()

    assert guide.read_bytes() == _packaged(tmp_path)
    assert guide.stat().st_mode & 0o777 == 0o600
    assert inventory.stat().st_mode & 0o777 == 0o600


def test_a_hard_link_to_the_guide_under_another_name_is_pruned(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    guide = directory / "CLAUDE.md"
    retired = directory / "old.md"
    retired.hardlink_to(guide)
    (directory / _MANIFEST).write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")

    subtree.plan(refresh=True).apply()

    assert not retired.exists()
    assert guide.read_bytes() == _packaged(tmp_path)


@pytest.mark.parametrize("refresh", [False, True])
def test_the_inventory_always_lists_itself(tmp_path: Path, refresh: bool) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    (directory / _MANIFEST).write_text("CLAUDE.md\n", encoding="utf-8")

    subtree.plan(refresh=refresh).apply()

    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


def test_an_inventory_that_is_not_utf8_is_refused_naming_it(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    inventory = directory / _MANIFEST
    inventory.write_bytes(b"CLAUDE.md\n\xff\xfe\n")

    with pytest.raises(ValueError, match="is not valid UTF-8") as raised:
        subtree.plan(refresh=True)

    assert str(inventory) in str(raised.value)
    assert "move it aside and run enable again" in str(raised.value)


def test_a_refresh_reports_each_file_it_removes(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    retired = directory / "old.md"
    retired.write_text("retired\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")

    with SeedNotices.collected() as notices:
        subtree.plan(refresh=True).apply()

    assert notices == [f"removed {retired}, no longer shipped"]


def test_a_listed_directory_is_left_alone_and_reported(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    listed = directory / "notes"
    listed.mkdir()
    (listed / "keep.md").write_text("kept\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(f"{_SHIPPED}notes\n", encoding="utf-8")

    with SeedNotices.collected() as notices:
        subtree.plan(refresh=True).apply()

    assert notices == [
        f"{listed} is a directory; left alone and dropped from the inventory"
    ]
    assert (listed / "keep.md").read_text(encoding="utf-8") == "kept\n"
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


def test_a_failure_after_the_guide_write_leaves_a_retry_that_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtree, directory = _subtree(tmp_path)
    guide = directory / "CLAUDE.md"
    retired = directory / "old.md"
    retired.write_text("retired\n", encoding="utf-8")
    # An inventory that does not list the guide, and no guide on disk: this
    # refresh writes the guide before it prunes.
    (directory / _MANIFEST).write_text(f"{_MANIFEST}\nold.md\n", encoding="utf-8")
    unlink = PinnedDirectory.unlink

    def refuse_retired(self: PinnedDirectory, name: str) -> None:
        if name == retired.name:
            raise PermissionError(1, "Operation not permitted", name)
        unlink(self, name)

    with monkeypatch.context() as patched:
        patched.setattr(PinnedDirectory, "unlink", refuse_retired)
        with pytest.raises(PermissionError):
            subtree.plan(refresh=True).apply()

    assert guide.is_file()
    subtree.plan(refresh=True).apply()
    assert not retired.exists()
    assert guide.read_bytes() == _packaged(tmp_path)
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED


def test_a_refresh_never_removes_a_local_convention_file(tmp_path: Path) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    private = directory / "config.local.yaml"
    private.write_text("token: mine\n", encoding="utf-8")
    (directory / _MANIFEST).write_text(
        f"{_SHIPPED}config.local.yaml\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="personal data by the local convention"):
        subtree.plan(refresh=True)
    assert private.read_text(encoding="utf-8") == "token: mine\n"


def test_a_hard_link_to_the_guide_under_another_case_is_pruned_where_case_is_kept(
    tmp_path: Path,
) -> None:
    """A link is the guide only when the disk has no entry of its own for it."""
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    guide = directory / "CLAUDE.md"
    alias = directory / "claude.md"
    folds = _is_case_insensitive(directory)
    if not folds:
        alias.hardlink_to(guide)
    (directory / _MANIFEST).write_text(f"{_SHIPPED}claude.md\n", encoding="utf-8")

    subtree.plan(refresh=True).apply()

    assert guide.read_bytes() == _packaged(tmp_path)
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED
    # Where the disk keeps case, the link was a retired file and is gone: the
    # guide has one name again.  Where it folds, claude.md is the guide.
    assert alias.exists() is folds
    assert guide.stat().st_nlink == 1


def test_a_hard_link_to_the_inventory_under_another_name_is_pruned(
    tmp_path: Path,
) -> None:
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    inventory = directory / _MANIFEST
    retired = directory / "old.md"
    retired.hardlink_to(inventory)
    inventory.write_text(f"{_SHIPPED}old.md\n", encoding="utf-8")

    subtree.plan(refresh=True).apply()

    assert not retired.exists()
    assert inventory.read_text(encoding="utf-8") == _SHIPPED


def test_a_guide_stored_under_another_case_survives_a_refresh(tmp_path: Path) -> None:
    """One file the disk opens under both spellings is the guide, not a retiree."""
    subtree, directory = _subtree(tmp_path)
    subtree.plan(refresh=False).apply()
    guide = directory / "CLAUDE.md"
    stored = directory / "claude.md"
    folds = _is_case_insensitive(directory)
    guide.rename(stored)
    (directory / _MANIFEST).write_text(f"{_SHIPPED}claude.md\n", encoding="utf-8")

    subtree.plan(refresh=True).apply()

    assert guide.read_bytes() == _packaged(tmp_path)
    assert (directory / _MANIFEST).read_text(encoding="utf-8") == _SHIPPED
    # Where case is kept, claude.md was a separate retired file and is gone.
    assert stored.exists() is folds

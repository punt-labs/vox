"""Removals, the umask and lock roots never follow a link or race the umask.

Each test plants a link where a path-based call would follow it, and requires
that the file outside the repository is still there, or that nothing outside was
made.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _installers import INSTALLERS
from _vox_repos import init_repo_with_baseline

from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.core.regular_text_file import RegularTextFile
from punt_vox.core.sibling_lock import SiblingLock
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.tool_owned_file import ToolOwnedFile

if TYPE_CHECKING:
    from punt_vox.core.enablement_status import EnablementScope

_SCOPES: tuple[EnablementScope, ...] = ("project", "local")


def _outside_with(tmp_path: Path, relative: str) -> tuple[Path, Path]:
    """Return an outside directory and a file in it at *relative*."""
    outside = tmp_path / "outside"
    victim = outside / relative
    victim.parent.mkdir(parents=True)
    victim.write_text("keep\n", encoding="utf-8")
    return outside, victim


def test_removing_a_tool_owned_file_behind_a_linked_ancestor_deletes_nothing(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside, victim = _outside_with(tmp_path, "vox/enabled")
    (repo / ".punt-labs").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        ToolOwnedFile(repo / ".punt-labs" / "vox" / "enabled", repo).remove()

    assert victim.read_text(encoding="utf-8") == "keep\n"


def test_removing_an_absent_tool_owned_file_is_a_no_op(tmp_path: Path) -> None:
    ToolOwnedFile(tmp_path / "vox" / "enabled", tmp_path).remove()

    assert not (tmp_path / "vox").exists()


def test_removing_a_regular_text_file_in_a_linked_directory_deletes_nothing(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside, victim = _outside_with(tmp_path, "exclude")
    (repo / "info").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        RegularTextFile(repo / "info" / "exclude").remove()

    assert victim.read_text(encoding="utf-8") == "keep\n"


@pytest.mark.parametrize("scope", _SCOPES)
def test_purge_does_not_delete_through_a_directory_swapped_in_after_the_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: EnablementScope
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo_with_baseline(repo)
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)
    enablement.enable()
    outside, victim = _outside_with(tmp_path, "keep.txt")
    vox = repo / ".punt-labs" / ("vox" if scope == "project" else "local/vox")
    real_disable = RepoEnablement.disable

    def disable_then_swap(self: RepoEnablement, **kwargs: bool) -> object:
        result = real_disable(self, **kwargs)
        vox.rename(vox.with_name("vox.moved"))
        vox.symlink_to(outside, target_is_directory=True)
        return result

    monkeypatch.setattr(RepoEnablement, "disable", disable_then_swap)

    with pytest.raises(ValueError, match="symlink"):
        enablement.purge()

    assert victim.read_text(encoding="utf-8") == "keep\n"


def test_a_new_file_never_reads_the_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the umask sets it for a moment, and a racing thread's files get 0666."""
    calls: list[int] = []
    real = os.umask

    def counting(mask: int) -> int:
        calls.append(mask)
        return real(mask)

    monkeypatch.setattr(os, "umask", counting)
    with PinnedDirectory.opened(tmp_path) as directory:
        directory.replace_text("new.txt", "x\n", new_file_mode=0o644)

    assert calls == []


def test_a_new_file_takes_the_umask_a_racing_thread_set(tmp_path: Path) -> None:
    old = os.umask(0o077)
    stop = threading.Event()

    def creator() -> None:
        index = 0
        while not stop.is_set():
            (tmp_path / f"theirs{index}").write_text("x", encoding="utf-8")
            index += 1

    thread = threading.Thread(target=creator)
    thread.start()
    try:
        with PinnedDirectory.opened(tmp_path) as directory:
            for index in range(200):
                directory.replace_text(f"ours{index}", "x\n", new_file_mode=0o644)
    finally:
        stop.set()
        thread.join()
        os.umask(old)

    modes = {
        path.stat().st_mode & 0o777
        for path in tmp_path.iterdir()
        if path.name.startswith("theirs")
    }
    assert modes, "the racing thread made no file, so the test proved nothing"
    assert modes <= {0o600}


def test_withdrawing_after_the_info_directory_became_a_link_makes_nothing_there(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    writer = VoxGitignore.for_exclude(repo / ".git" / "info" / "exclude", repo)
    assert writer.ensure() is True
    (repo / ".git" / "info").rename(repo / ".git" / "info.moved")
    (repo / ".git" / "info").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        writer.withdraw()

    assert list(outside.iterdir()) == []


def test_a_named_pipe_lock_with_no_reader_is_a_refusal_not_a_traceback(
    tmp_path: Path,
) -> None:
    lock = SiblingLock(tmp_path / "CLAUDE.md")
    os.mkfifo(lock.path)

    with pytest.raises(ValueError, match="not a regular file"), lock.held():
        pass


def test_withdrawing_after_the_git_directory_became_a_link_makes_nothing_there(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "info").mkdir(parents=True)
    writer = VoxGitignore.for_exclude(repo / ".git" / "info" / "exclude", repo)
    assert writer.ensure() is True
    (repo / ".git").rename(repo / ".git.moved")
    (repo / ".git").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        writer.withdraw()

    assert list((outside / "info").iterdir()) == []


def test_a_file_that_cannot_be_read_is_still_replaced(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    path = tmp_path / "vox" / "enabled"
    path.parent.mkdir()
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o200)

    assert ToolOwnedFile(path, tmp_path).write("new\n") is True

    path.chmod(0o600)
    assert path.read_text(encoding="utf-8") == "new\n"


def test_an_entry_that_vanishes_does_not_stop_the_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vox = tmp_path / ".punt-labs" / "vox"
    vox.mkdir(parents=True)
    for name in ("a", "b", "c", "enabled"):
        (vox / name).write_text("x", encoding="utf-8")
    real = PinnedDirectory.discard
    calls: list[str] = []

    def vanish_first(self: PinnedDirectory, name: str) -> None:
        calls.append(name)
        if len(calls) == 1:
            raise FileNotFoundError(name)
        real(self, name)

    monkeypatch.setattr(PinnedDirectory, "discard", vanish_first)

    ToolOwnedFile(vox / "enabled", tmp_path).purge_directory("enabled")

    # The first entry "vanished" (the patch removed nothing); every other one,
    # but the one kept by name, went.
    assert len(calls) == 3
    assert sorted(p.name for p in vox.iterdir()) == sorted(["enabled", calls[0]])

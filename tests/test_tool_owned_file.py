"""Tests for the symlink-refusing tool-owned file writer."""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO, TYPE_CHECKING

import pytest

from punt_vox.setup.tool_owned_file import ToolOwnedFile

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def test_write_creates_parent_and_file(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "dir" / "marker"
    ToolOwnedFile(target, tmp_path).write("body\n")
    assert target.read_text(encoding="utf-8") == "body\n"


def test_write_overwrites_wholesale(tmp_path: Path) -> None:
    target = tmp_path / "marker"
    target.write_text("stale longer content\n", encoding="utf-8")
    ToolOwnedFile(target, tmp_path).write("fresh\n")
    # O_TRUNC replaces, never appends or leaves a tail of the old bytes.
    assert target.read_text(encoding="utf-8") == "fresh\n"


def test_write_refuses_symlink_and_leaves_target_untouched(tmp_path: Path) -> None:
    """A symlink at the path is refused; the link target is never overwritten."""
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    link = tmp_path / "marker"
    link.symlink_to(secret)

    with pytest.raises(ValueError, match="symlink at a tool-owned path"):
        ToolOwnedFile(link, tmp_path).write("overwrite\n")

    assert link.is_symlink()
    assert secret.read_text(encoding="utf-8") == "TOP SECRET\n"


def test_write_refuses_dangling_symlink(tmp_path: Path) -> None:
    """A symlink to a not-yet-existing path is refused, not materialized."""
    link = tmp_path / "marker"
    link.symlink_to(tmp_path / "does-not-exist")

    with pytest.raises(ValueError, match="symlink at a tool-owned path"):
        ToolOwnedFile(link, tmp_path).write("x\n")

    assert link.is_symlink()
    assert not (tmp_path / "does-not-exist").exists()


def test_write_refuses_symlinked_ancestor_directory(tmp_path: Path) -> None:
    """A symlinked *intermediate* dir is refused with nothing written in its target.

    O_NOFOLLOW guards only the leaf and fires only at open time, after mkdir. An
    untrusted repo that plants ``.punt-labs`` as a symlink to a directory outside
    the repo must be refused *before* mkdir, so no directory or file is ever
    created in the symlink's target.
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".punt-labs").symlink_to(outside)
    target = repo / ".punt-labs" / "vox" / "enabled"

    with pytest.raises(ValueError, match="symlinked ancestor"):
        ToolOwnedFile(target, repo).write("x\n")

    # The symlink target gained neither the intermediate dir nor the leaf.
    assert not (outside / "vox").exists()
    assert list(outside.iterdir()) == []


def test_write_refuses_symlinked_deep_ancestor(tmp_path: Path) -> None:
    """A symlink deeper in the ancestor chain (``.punt-labs/vox``) is refused too."""
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    (repo / ".punt-labs").mkdir(parents=True)
    (repo / ".punt-labs" / "vox").symlink_to(outside)
    target = repo / ".punt-labs" / "vox" / "enabled"

    with pytest.raises(ValueError, match="symlinked ancestor"):
        ToolOwnedFile(target, repo).write("x\n")

    assert not (outside / "enabled").exists()
    assert list(outside.iterdir()) == []


def test_is_present_true_for_regular_file(tmp_path: Path) -> None:
    target = tmp_path / "marker"
    target.write_text("x\n", encoding="utf-8")
    assert ToolOwnedFile(target, tmp_path).is_present()


def test_is_present_false_for_symlink(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("x\n", encoding="utf-8")
    link = tmp_path / "marker"
    link.symlink_to(secret)
    # A symlink -- even one pointing at a real file -- is not a legitimate marker.
    assert not ToolOwnedFile(link, tmp_path).is_present()


def test_remove_deletes_symlink_without_following(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "marker"
    link.symlink_to(secret)

    ToolOwnedFile(link, tmp_path).remove()

    assert not link.exists()
    # unlink removes the link, never its target.
    assert secret.read_text(encoding="utf-8") == "keep\n"


def test_remove_absent_is_a_clean_no_op(tmp_path: Path) -> None:
    ToolOwnedFile(tmp_path / "never-created", tmp_path).remove()


def test_write_replaces_a_hard_linked_file_without_changing_the_other_name(
    tmp_path: Path,
) -> None:
    path = tmp_path / "vox" / "CLAUDE.md"
    path.parent.mkdir()
    path.write_text("old\n", encoding="utf-8")
    other = tmp_path / "other.txt"
    other.hardlink_to(path)

    assert ToolOwnedFile(path, tmp_path).write("new\n") is True

    assert path.read_text(encoding="utf-8") == "new\n"
    assert other.read_text(encoding="utf-8") == "old\n"


def test_write_leaves_no_temp_file(tmp_path: Path) -> None:
    path = tmp_path / "vox" / "CLAUDE.md"
    ToolOwnedFile(path, tmp_path).write("new\n")
    assert [entry.name for entry in path.parent.iterdir()] == ["CLAUDE.md"]


@pytest.fixture
def umask() -> Iterator[Callable[[int], int]]:
    """Return a setter for the process umask, restored after the test."""
    original = os.umask(0o022)
    os.umask(original)
    yield os.umask
    os.umask(original)


@pytest.mark.parametrize(("mask", "mode"), [(0o022, 0o644), (0o077, 0o644)])
def test_a_new_file_gets_mode_0644_whatever_the_umask(
    tmp_path: Path, umask: Callable[[int], int], mask: int, mode: int
) -> None:
    path = tmp_path / "vox" / "CLAUDE.md"
    umask(mask)
    ToolOwnedFile(path, tmp_path).write("new\n")
    assert path.stat().st_mode & 0o777 == mode


def test_a_rewrite_keeps_the_existing_mode(tmp_path: Path) -> None:
    path = tmp_path / "vox" / "CLAUDE.md"
    path.parent.mkdir()
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o600)
    ToolOwnedFile(path, tmp_path).write("new\n")
    assert path.stat().st_mode & 0o777 == 0o600


def test_refuse_unwritable_refuses_a_directory(tmp_path: Path) -> None:
    path = tmp_path / "vox" / "enabled"
    path.mkdir(parents=True)
    with pytest.raises(ValueError, match="is not a regular file"):
        ToolOwnedFile(path, tmp_path).refuse_unwritable()


def test_refuse_unwritable_accepts_an_absent_or_regular_file(tmp_path: Path) -> None:
    path = tmp_path / "vox" / "enabled"
    ToolOwnedFile(path, tmp_path).refuse_unwritable()
    path.parent.mkdir()
    path.write_text("on\n", encoding="utf-8")
    ToolOwnedFile(path, tmp_path).refuse_unwritable()


def test_the_temp_of_an_existing_file_is_private_while_it_is_written(
    tmp_path: Path,
    umask: Callable[[int], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A group member cannot open the temp for writing before it is renamed.

    A new file's temp takes the umask's mode from the kernel at creation; the
    umask is never read to set it afterwards.
    """
    path = tmp_path / "vox" / "CLAUDE.md"
    path.parent.mkdir()
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o664)
    umask(0o002)
    modes: list[int] = []
    fdopen = os.fdopen

    def spy(fd: int, mode: str) -> IO[bytes]:
        if "w" in mode:
            modes.append(os.fstat(fd).st_mode & 0o777)
        return fdopen(fd, mode)

    monkeypatch.setattr(os, "fdopen", spy)
    ToolOwnedFile(path, tmp_path).write("new\n")

    assert modes == [0o600]
    assert path.stat().st_mode & 0o777 == 0o664


def test_an_empty_text_creates_a_missing_file(tmp_path: Path) -> None:
    """A missing file reads as empty text, which is not a match."""
    path = tmp_path / "vox" / "enabled"

    assert ToolOwnedFile(path, tmp_path).write("") is True
    assert path.read_text(encoding="utf-8") == ""


def test_a_new_file_is_0644_under_umask_002(
    tmp_path: Path, umask: Callable[[int], int]
) -> None:
    umask(0o002)
    path = tmp_path / "vox" / "CLAUDE.md"

    ToolOwnedFile(path, tmp_path).write("new\n")

    assert path.stat().st_mode & 0o777 == 0o644

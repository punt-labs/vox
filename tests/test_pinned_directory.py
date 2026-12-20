"""Tests for the descriptor-pinned directory (``PinnedDirectory``)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from punt_vox.core.pinned_directory import PinnedDirectory


def test_opened_creates_a_missing_directory(tmp_path: Path) -> None:
    target = tmp_path / "a" / ".claude"
    with PinnedDirectory.opened(target) as directory:
        assert directory.read_text("settings.json") == ""
    assert target.is_dir()


def test_opened_refuses_a_symlinked_directory(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="is a symlink"), PinnedDirectory.opened(link):
        pass


def test_replace_text_round_trips_and_leaves_no_temp(tmp_path: Path) -> None:
    with PinnedDirectory.opened(tmp_path) as directory:
        directory.replace_text("settings.json", "{}\n", new_file_mode=0o644)
        assert directory.read_text("settings.json") == "{}\n"
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_replace_text_gives_a_new_file_mode_0644_under_umask_022(
    tmp_path: Path,
) -> None:
    before = os.umask(0o022)
    try:
        with PinnedDirectory.opened(tmp_path) as directory:
            directory.replace_text("settings.json", "{}", new_file_mode=0o644)
    finally:
        os.umask(before)
    assert stat.S_IMODE((tmp_path / "settings.json").stat().st_mode) == 0o644


def test_replace_text_keeps_an_existing_mode(tmp_path: Path) -> None:
    target = tmp_path / "settings.json"
    target.write_text("{}", encoding="utf-8")
    target.chmod(0o600)
    with PinnedDirectory.opened(tmp_path) as directory:
        directory.replace_text("settings.json", '{"a": 1}', new_file_mode=0o644)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8") == '{"a": 1}'


def test_read_text_refuses_a_symlinked_member(tmp_path: Path) -> None:
    victim = tmp_path / "victim.json"
    victim.write_text("secret", encoding="utf-8")
    pinned = tmp_path / "pinned"
    pinned.mkdir()
    (pinned / "settings.json").symlink_to(victim)
    with (
        PinnedDirectory.opened(pinned) as directory,
        pytest.raises(ValueError, match="is a symlink"),
    ):
        directory.read_text("settings.json")


def test_replace_text_refuses_a_symlinked_member(tmp_path: Path) -> None:
    victim = tmp_path / "victim.json"
    victim.write_text("{}", encoding="utf-8")
    pinned = tmp_path / "pinned"
    pinned.mkdir()
    (pinned / "settings.json").symlink_to(victim)
    with (
        PinnedDirectory.opened(pinned) as directory,
        pytest.raises(ValueError, match="symlinked"),
    ):
        directory.replace_text("settings.json", "pwned", new_file_mode=0o644)
    assert victim.read_text(encoding="utf-8") == "{}"
    assert sorted(p.name for p in pinned.iterdir()) == ["settings.json"]


def test_read_text_refuses_a_fifo_without_hanging(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "settings.json")
    with (
        PinnedDirectory.opened(tmp_path) as directory,
        pytest.raises(ValueError, match="not a regular file"),
    ):
        directory.read_text("settings.json")


def test_replace_text_removes_the_temp_when_the_rename_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_replace(*_args: object, **_kwargs: object) -> None:
        raise OSError("rename failed")

    monkeypatch.setattr("punt_vox.core.pinned_directory.os.replace", failing_replace)
    with (
        PinnedDirectory.opened(tmp_path) as directory,
        pytest.raises(OSError, match="rename failed"),
    ):
        directory.replace_text("settings.json", "{}", new_file_mode=0o644)
    assert list(tmp_path.iterdir()) == []


def _open_descriptors() -> int:
    """Count this process's open descriptors (``/proc`` on Linux, ``/dev/fd`` else)."""
    root = Path("/proc/self/fd")
    if not root.exists():
        root = Path("/dev/fd")
    return len(list(root.iterdir()))


def test_walked_creates_missing_directories(tmp_path: Path) -> None:
    with PinnedDirectory.walked(tmp_path, ("a", "b")) as directory:
        directory.replace_text("x.md", "hi\n", new_file_mode=0o644)
    assert (tmp_path / "a" / "b" / "x.md").read_text(encoding="utf-8") == "hi\n"


def test_walked_without_create_refuses_an_absent_directory(tmp_path: Path) -> None:
    with (
        pytest.raises(FileNotFoundError),
        PinnedDirectory.walked(tmp_path, ("a", "b"), create=False),
    ):
        pass
    assert list(tmp_path.iterdir()) == []


def test_walked_refuses_a_symlinked_component(tmp_path: Path) -> None:
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    (tmp_path / "link").symlink_to(real)
    with (
        pytest.raises(ValueError, match="is a symlink"),
        PinnedDirectory.walked(tmp_path, ("link", "sub")),
    ):
        pass


def test_walked_refuses_a_relative_base() -> None:
    with (
        pytest.raises(ValueError, match="absolute"),
        PinnedDirectory.walked(Path("relative")),
    ):
        pass


def test_walked_leaves_no_descriptor_open_after_a_refusal(tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(tmp_path)
    before = _open_descriptors()
    with (
        pytest.raises(ValueError, match="is a symlink"),
        PinnedDirectory.walked(tmp_path, ("link",)),
    ):
        pass
    assert _open_descriptors() == before


def test_walked_opens_no_directory_above_its_base_for_reading(tmp_path: Path) -> None:
    """A base under an ancestor the user can search but not list is still opened."""
    if os.geteuid() == 0:
        pytest.skip("root reads every directory")
    ancestor = tmp_path / "ancestor"
    (ancestor / "repo").mkdir(parents=True)
    ancestor.chmod(0o300)
    try:
        with PinnedDirectory.walked(ancestor / "repo", ("sub",)) as directory:
            directory.replace_text("x.md", "hi\n", new_file_mode=0o644)
    finally:
        ancestor.chmod(0o700)
    assert (ancestor / "repo" / "sub" / "x.md").read_text(encoding="utf-8") == "hi\n"


def test_below_reaches_a_directory_the_user_cannot_read(tmp_path: Path) -> None:
    if os.geteuid() == 0 or not hasattr(os, "O_PATH"):
        pytest.skip("needs a non-root user and O_PATH to open an unreadable directory")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub").chmod(0o300)
    try:
        with PinnedDirectory.walked(tmp_path, ("sub",)) as directory:
            directory.replace_text("x.md", "hi\n", new_file_mode=0o644)
    finally:
        (tmp_path / "sub").chmod(0o700)


def test_a_directory_made_by_a_racing_writer_is_opened_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The creator that loses the ``mkdir`` race finds a link where it expected none."""
    outside = tmp_path / "outside"
    outside.mkdir()
    base = tmp_path / "repo"
    base.mkdir()
    real_mkdir = os.mkdir

    def racing_mkdir(
        name: str, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> None:
        (base / name).symlink_to(outside)  # the racer wins with a link
        real_mkdir(name, mode, dir_fd=dir_fd)

    monkeypatch.setattr("punt_vox.core.pinned_directory.os.mkdir", racing_mkdir)
    with (
        pytest.raises(ValueError, match="is a symlink"),
        PinnedDirectory.walked(base, ("d",)),
    ):
        pass
    assert list(outside.iterdir()) == []


def test_a_directory_made_by_a_racing_writer_is_entered_when_it_is_real(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "repo"
    base.mkdir()
    real_mkdir = os.mkdir

    def racing_mkdir(
        name: str, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> None:
        real_mkdir(base / name)
        real_mkdir(name, mode, dir_fd=dir_fd)

    monkeypatch.setattr("punt_vox.core.pinned_directory.os.mkdir", racing_mkdir)
    with PinnedDirectory.walked(base, ("d",)) as directory:
        directory.replace_text("x.md", "hi\n", new_file_mode=0o644)
    assert (base / "d" / "x.md").exists()


@pytest.mark.parametrize("mask", [0o002, 0o077])
def test_a_new_file_is_0644_whatever_the_umask(tmp_path: Path, mask: int) -> None:
    """The mode is fixed, and set without reading the umask."""
    before = os.umask(mask)
    try:
        with PinnedDirectory.opened(tmp_path) as directory:
            directory.replace_text("new.json", "{}", new_file_mode=0o644)
    finally:
        os.umask(before)
    assert stat.S_IMODE((tmp_path / "new.json").stat().st_mode) == 0o644


def test_names_and_discard_leak_no_descriptor(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f").write_text("x", encoding="utf-8")
    (tmp_path / "b").write_text("x", encoding="utf-8")
    before = _open_descriptors()
    with PinnedDirectory.opened(tmp_path) as directory:
        assert sorted(directory.names()) == ["a", "b"]
        directory.discard("a")
        directory.discard("b")
        directory.unlink("missing")
        assert directory.names() == ()

    assert _open_descriptors() == before


def test_discard_directory_refuses_a_symlink_and_leaves_its_target(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x", encoding="utf-8")
    base = tmp_path / "base"
    base.mkdir()
    (base / "link").symlink_to(outside, target_is_directory=True)

    with PinnedDirectory.opened(base) as directory, pytest.raises(ValueError):
        directory.discard_directory("link")

    assert (outside / "keep").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
def test_a_climb_that_cannot_reach_the_pinned_root_refuses(
    tmp_path: Path,
) -> None:
    """An ancestor the user cannot search, before the pinned root, is a refusal.

    The directory is not below the pinned root here, so the climb must pass
    ``outer``; ``outer`` cannot be searched, so its ancestry is unverified.
    """
    outer = tmp_path / "outer"
    (outer / "repo").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    other = elsewhere.stat()
    with PinnedDirectory.opened(outer / "repo", create=False) as directory:
        outer.chmod(0o600)
        try:
            with pytest.raises(ValueError, match="cannot be verified"):
                directory.claimed_by(
                    "x.md", (elsewhere,), root=(other.st_dev, other.st_ino)
                )
        finally:
            outer.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
def test_a_climb_stops_at_the_pinned_root_without_opening_its_parent(
    tmp_path: Path,
) -> None:
    outer = tmp_path / "outer"
    (outer / "repo").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with PinnedDirectory.opened(outer / "repo", create=False) as directory:
        outer.chmod(0o600)
        try:
            assert (
                directory.claimed_by("x.md", (elsewhere,), root=directory.identity)
                is None
            )
        finally:
            outer.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
def test_an_ancestor_reached_before_the_climb_ends_is_still_claimed(
    tmp_path: Path,
) -> None:
    mid = tmp_path / "outer" / "mid"
    (mid / "repo").mkdir(parents=True)
    with (
        PinnedDirectory.opened(mid, create=False) as pinned,
        PinnedDirectory.opened(mid / "repo", create=False) as directory,
    ):
        mid.chmod(0o600)
        try:
            assert directory.claimed_by("x.md", (mid,), root=pinned.identity) == mid
        finally:
            mid.chmod(0o700)

"""Tests for host-link containment (``HostLink``)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from punt_vox.plugins.claude_code.host_link import HostLink

if TYPE_CHECKING:
    from collections.abc import Iterator


def test_a_regular_file_is_its_own_write_target(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("x\n", encoding="utf-8")
    assert HostLink(host).write_target() == host


def test_an_absent_host_is_its_own_write_target(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    assert HostLink(host).write_target() == host


@pytest.mark.parametrize("target", ["AGENTS.md", "docs/AGENTS.md"])
def test_a_link_into_its_own_directory_writes_the_target(
    tmp_path: Path, target: str
) -> None:
    real = tmp_path / target
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("x\n", encoding="utf-8")
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(target)
    assert HostLink(host).write_target() == real.resolve()


def test_a_dangling_link_into_its_own_directory_writes_the_new_file(
    tmp_path: Path,
) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("AGENTS.md")
    assert HostLink(host).write_target() == (tmp_path / "AGENTS.md").resolve()


def test_a_link_to_the_parent_directory_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("x\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to(Path("..") / "victim.txt")

    expected = (
        f"CLAUDE.md links outside its directory to {str(victim.resolve())!r}; "
        "refusing to write through it"
    )
    with pytest.raises(ValueError, match=re.escape(expected)):
        HostLink(host).write_target()


def test_a_dangling_link_that_climbs_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    host = repo / "CLAUDE.md"
    host.symlink_to(Path("missing") / ".." / "AGENTS.md")
    with pytest.raises(ValueError, match="refusing to write through it"):
        HostLink(host).write_target()


def test_a_link_loop_is_refused(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    other = tmp_path / "AGENTS.md"
    host.symlink_to(other.name)
    other.symlink_to(host.name)
    with pytest.raises(ValueError, match="symlink loop"):
        HostLink(host).write_target()


def test_refusal_escapes_control_characters(tmp_path: Path) -> None:
    outside = tmp_path / "out\x07side"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    host = repo / "CLAUDE.md"
    host.symlink_to(outside / "victim.txt")

    with pytest.raises(ValueError) as raised:
        HostLink(host).write_target()

    assert "\x07" not in str(raised.value)
    assert "out\\x07side" in str(raised.value)


def test_host_is_the_path_as_written(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("AGENTS.md")
    assert HostLink(host).host == host


@pytest.mark.parametrize("target", ["docs", "."])
def test_a_link_to_a_directory_is_refused(tmp_path: Path, target: str) -> None:
    (tmp_path / "docs").mkdir()
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(target)

    expected = (
        f"CLAUDE.md resolves to {str((tmp_path / target).resolve())!r}, "
        "which is not a regular file; refusing to write through it"
    )
    with pytest.raises(ValueError, match=re.escape(expected)):
        HostLink(host).write_target()


def test_a_host_that_is_a_directory_is_refused(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.mkdir()
    with pytest.raises(ValueError, match="not a regular file"):
        HostLink(host).write_target()


@pytest.mark.parametrize(
    "link_text", [Path("e") / "missing" / "..", Path("e") / "missing" / ".." / "."]
)
def test_a_dangling_chain_climbing_inside_a_directory_link_is_refused(
    tmp_path: Path, link_text: Path
) -> None:
    (tmp_path / "e").mkdir()
    (tmp_path / "d").symlink_to(link_text)
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(Path("d") / "new.md")

    expected = (
        "CLAUDE.md is a dangling link whose chain contains '..'; "
        "refusing to write through it"
    )
    with pytest.raises(ValueError, match=re.escape(expected)):
        HostLink(host).write_target()


def test_a_dangling_chain_through_a_plain_directory_link_is_accepted(
    tmp_path: Path,
) -> None:
    (tmp_path / "e").mkdir()
    (tmp_path / "d").symlink_to("e")
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(Path("d") / "new.md")

    assert HostLink(host).write_target() == (tmp_path / "e" / "new.md").resolve()


def test_refuse_inside_refuses_a_link_into_a_named_directory(tmp_path: Path) -> None:
    deposit = tmp_path / "vox"
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("vox/CLAUDE.md")
    expected = f"'CLAUDE.md' links into vox's own directory {str(deposit)!r}"
    with pytest.raises(ValueError, match=re.escape(expected)):
        HostLink(host).refuse_inside((deposit,), "enable")


def test_refuse_inside_accepts_a_plain_host(tmp_path: Path) -> None:
    HostLink(tmp_path / "CLAUDE.md").refuse_inside((tmp_path / "vox",), "enable")


def test_refuse_inside_still_refuses_an_escaping_link(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "victim.txt").write_text("x\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to(Path("..") / "victim.txt")
    with pytest.raises(ValueError, match="links outside its directory"):
        HostLink(host).refuse_inside((), "enable")


def test_a_link_refusal_ends_with_the_way_out(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("vox/CLAUDE.md")
    with pytest.raises(ValueError, match=r"then run disable again$"):
        HostLink(host).refuse_inside((tmp_path / "vox",), "disable")


def test_a_host_that_is_a_directory_gets_no_link_advice(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.mkdir()
    with pytest.raises(ValueError, match=r"not a regular file") as raised:
        HostLink(host).refuse_inside((), "disable")
    assert "replace the link" not in str(raised.value)


def test_a_dangling_link_that_needs_a_directory_is_refused(tmp_path: Path) -> None:
    """``AGENTS.md/`` names a directory: a file written there would not open."""
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("AGENTS.md/")

    with pytest.raises(ValueError, match="must be a directory"):
        HostLink(host).write_target()
    assert not (tmp_path / "AGENTS.md").exists()


def test_an_absolute_link_spelling_its_directory_in_another_case(
    tmp_path: Path,
) -> None:
    """A folding disk opens ``REPO`` as ``repo``; a case-keeping one does not."""
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "AGENTS.md"
    target.write_text("agents\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to(tmp_path / "REPO" / "AGENTS.md")

    if (tmp_path / "REPO").exists():
        assert HostLink(host).write_target().samefile(target)
    else:
        # Here REPO is a sibling directory: a file in it is outside.
        (tmp_path / "REPO").mkdir()
        (tmp_path / "REPO" / "AGENTS.md").write_text("other\n", encoding="utf-8")
        with pytest.raises(ValueError, match="links outside its directory"):
            HostLink(host).write_target()


@pytest.mark.parametrize("text", ["AGENTS.md/.", "AGENTS.md/./", "."])
def test_a_dangling_link_ending_in_a_dot_needs_a_directory(
    tmp_path: Path, text: str
) -> None:
    """A last component of ``.`` names a directory, as a trailing ``/`` does."""
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(text)

    with pytest.raises(ValueError, match="refusing"):
        HostLink(host).write_target()
    assert not (tmp_path / "AGENTS.md").exists()


def test_a_dangling_link_ending_in_dot_dot_is_refused(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("AGENTS.md/..")

    with pytest.raises(ValueError, match="refusing"):
        HostLink(host).write_target()


def _case_insensitive(directory: Path) -> bool:
    """Return whether *directory* sits on a disk that ignores case."""
    (directory / "Probe").mkdir()
    return (directory / "pROBE").exists()


@pytest.fixture
def unreadable(tmp_path: Path) -> Iterator[Path]:
    """Yield a directory the user can search and write but not read (mode 0o300)."""
    directory = tmp_path / "sub"
    directory.mkdir()
    directory.chmod(0o300)
    try:
        yield directory
    finally:
        directory.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.parametrize("target", ["AGENTS.md", "docs/AGENTS.md"])
def test_a_dangling_link_in_a_directory_the_user_cannot_read_is_followed(
    unreadable: Path, target: str
) -> None:
    host = unreadable / "CLAUDE.md"
    host.symlink_to(target)

    assert HostLink(host).write_target() == unreadable.resolve() / target


def test_a_link_to_the_repo_spelled_in_another_case_is_contained(
    tmp_path: Path,
) -> None:
    if not _case_insensitive(tmp_path):
        pytest.skip("this disk keeps case, so REPO is another directory than repo")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("x\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to(tmp_path / "REPO" / "AGENTS.md")

    assert HostLink(host).write_target().samefile(repo / "AGENTS.md")


@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="needs /proc")
def test_a_link_resolving_to_another_spelling_of_the_repo_is_contained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a case-folding disk does, made runnable here.

    Resolving the link yields the repo under a name that is not its path, as
    ``REPO`` would be on such a disk; ``/proc/self/cwd`` is that other name.
    """
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "AGENTS.md").write_text("x\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("docs/AGENTS.md")
    monkeypatch.chdir(repo)
    alias = Path("/proc/self/cwd") / "docs" / "AGENTS.md"
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        return alias if self == host else real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)

    assert HostLink(host).write_target() == alias


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.parametrize("target", ["AGENTS.md", "docs/AGENTS.md"])
def test_a_dangling_link_in_an_unreadable_directory_needs_no_read_to_follow(
    unreadable: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Where the system has no ``O_PATH``, a directory opens only if it is readable.

    Reading the link's text must not open its directory at all: ``readlink``
    needs only the right to search it. ``raising=False`` lets the test run
    whether or not the class still has a flag to override.
    """
    monkeypatch.setattr(HostLink, "_SEARCH_ONLY", os.O_RDONLY, raising=False)
    host = unreadable / "CLAUDE.md"
    host.symlink_to(target)

    assert HostLink(host).write_target() == unreadable.resolve() / target


def test_a_rule_that_owns_nothing_climbs_no_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing owned means nothing to match, so no directory is opened for it."""
    from punt_vox.core.pinned_directory import PinnedDirectory

    def climbed(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the ancestors were climbed for a rule that owns nothing")

    monkeypatch.setattr(PinnedDirectory, "claimed_by", climbed)
    host = tmp_path / "CLAUDE.md"

    with HostLink(host).held(create=True) as (directory, name):
        directory.replace_text(name, "x\n", new_file_mode=0o644)

    assert host.read_text(encoding="utf-8") == "x\n"

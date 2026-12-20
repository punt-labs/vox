"""The host's destination is decided under the lock and reached without a second lookup.

Each test swaps something between the decision and the write, or while the lock
is awaited, and requires a refusal with every file outside the repository as it
was.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.sibling_lock import SiblingLock
from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport
from punt_vox.plugins.claude_code.host_link import HostLink

if TYPE_CHECKING:
    from collections.abc import Callable

_REPO = "@.punt-labs/vox/CLAUDE.md"


def _decide_then(
    monkeypatch: pytest.MonkeyPatch, *, call: int, act: Callable[[], None]
) -> None:
    """Run *act* right after the *call*-th ``HostLink.write_target`` returns."""
    real = HostLink.write_target
    calls = {"n": 0}

    def counted(self: HostLink) -> Path:
        target = real(self)
        calls["n"] += 1
        if calls["n"] == call:
            act()
        return target

    monkeypatch.setattr(HostLink, "write_target", counted)


@pytest.mark.parametrize("operation", ["register", "prune"])
def test_a_directory_swapped_after_the_decision_is_not_written_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    tail = f"{_REPO}\n" if operation == "prune" else ""
    (repo / "docs" / "agent.md").write_text(f"# a\n{tail}", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("docs/agent.md")

    def swap() -> None:
        (repo / "docs").rename(repo / "docs.orig")
        (repo / "docs").symlink_to(outside)

    # Call 1 is the early refusal before the lock; call 2 is the decision under it.
    _decide_then(monkeypatch, call=2, act=swap)

    with pytest.raises(ValueError):
        getattr(ClaudeMdImport(host, _REPO), operation)()

    assert list(outside.iterdir()) == []
    assert (repo / "docs.orig" / "agent.md").read_text(encoding="utf-8") == (
        f"# a\n{tail}"
    )


@pytest.mark.parametrize("operation", ["register", "prune"])
def test_a_directory_replaced_by_another_after_the_decision_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """A real directory swapped in is not the one whose identity was taken."""
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    tail = f"{_REPO}\n" if operation == "prune" else ""
    (repo / "docs" / "agent.md").write_text(f"# a\n{tail}", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("docs/agent.md")

    def swap() -> None:
        (repo / "docs").rename(repo / "docs.orig")
        (repo / "docs").mkdir()
        (repo / "docs" / "agent.md").write_text(f"# b\n{tail}", encoding="utf-8")

    real_identity = HostLink._identity

    def identity_then_swap(directory: Path) -> tuple[int, int] | None:
        identity = real_identity(directory)
        swap()
        return identity

    monkeypatch.setattr(HostLink, "_identity", staticmethod(identity_then_swap))

    with pytest.raises(ValueError, match="changed while vox held its lock"):
        getattr(ClaudeMdImport(host, _REPO), operation)()

    assert (repo / "docs" / "agent.md").read_text(encoding="utf-8") == f"# b\n{tail}"


@pytest.mark.parametrize("operation", ["register", "prune"])
def test_a_host_link_swapped_while_the_lock_is_awaited_is_decided_afresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """The destination chosen before the lock is not the one written after it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    tail = f"{_REPO}\n" if operation == "prune" else ""
    victim = tmp_path / "victim.txt"
    victim.write_text(f"# victim\n{tail}", encoding="utf-8")
    (repo / "AGENTS.md").write_text(f"# agents\n{tail}", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("AGENTS.md")
    writer = ClaudeMdImport(host, _REPO)
    real_acquire = SiblingLock._acquire

    def swap_the_host_link(self: SiblingLock, lock: int) -> None:
        real_acquire(self, lock)
        host.unlink()
        host.symlink_to(Path("..") / "victim.txt")

    monkeypatch.setattr(SiblingLock, "_acquire", swap_the_host_link)

    with pytest.raises(ValueError, match="links outside its directory"):
        getattr(writer, operation)()

    assert victim.read_text(encoding="utf-8") == f"# victim\n{tail}"
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == f"# agents\n{tail}"


def test_prune_creates_no_directory_for_a_dangling_link(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("newdir/AGENTS.md")

    assert ClaudeMdImport(host, _REPO).prune() is False
    assert not (tmp_path / "newdir").exists()


def test_register_creates_the_directory_a_dangling_link_names(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.symlink_to("newdir/AGENTS.md")

    assert ClaudeMdImport(host, _REPO).register() is True
    assert (tmp_path / "newdir" / "AGENTS.md").read_text(encoding="utf-8") == (
        f"{_REPO}\n"
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_host_below_an_ancestor_the_user_cannot_read_is_written(
    tmp_path: Path,
) -> None:
    ancestor = tmp_path / "ancestor"
    (ancestor / "repo").mkdir(parents=True)
    host = ancestor / "repo" / "CLAUDE.md"
    ancestor.chmod(0o300)
    try:
        assert ClaudeMdImport(host, _REPO).register() is True
    finally:
        ancestor.chmod(0o700)
    assert host.read_text(encoding="utf-8") == f"{_REPO}\n"


@pytest.mark.parametrize("operation", ["register", "prune"])
def test_a_directory_swapped_between_the_rule_check_and_the_capture_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """The identity is taken from the descriptor the check ran against.

    Taking it after the check would take the swapped-in directory as the
    decided one, and the write would land in it.
    """
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    tail = f"{_REPO}\n" if operation == "prune" else ""
    (repo / "docs" / "agent.md").write_text(f"# a\n{tail}", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("docs/agent.md")
    real_refuse = HostLink._refuse_destination

    def check_then_swap(self: HostLink, target: Path) -> None:
        real_refuse(self, target)
        (repo / "docs").rename(repo / "docs.orig")
        (repo / "docs").mkdir()
        (repo / "docs" / "agent.md").write_text(f"# b\n{tail}", encoding="utf-8")

    monkeypatch.setattr(HostLink, "_refuse_destination", check_then_swap)

    with pytest.raises(ValueError, match="changed while vox held its lock"):
        getattr(ClaudeMdImport(host, _REPO), operation)()

    assert (repo / "docs" / "agent.md").read_text(encoding="utf-8") == f"# b\n{tail}"

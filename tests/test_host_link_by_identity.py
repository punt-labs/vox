"""The rule is applied to the directory the write lands in, by identity.

A path check reads the path, and a path can be made to name another directory
for exactly as long as the check takes. These tests swap a directory away while
the rule runs, and put it back (or leave the other one) before the write.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.host_rule import HostRule
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.plugins.claude_code.host_link import HostLink


def _layout(tmp_path: Path) -> tuple[Path, Path]:
    """Return the repo and the file vox owns, which ``docs/agent.md`` hard-links."""
    repo = tmp_path / "repo"
    (repo / "vox").mkdir(parents=True)
    (repo / "docs").mkdir()
    (repo / "docs2").mkdir()
    owned = repo / "vox" / "owned.md"
    owned.write_text("vox's own\n", encoding="utf-8")
    (repo / "docs" / "agent.md").hardlink_to(owned)
    (repo / "docs2" / "agent.md").write_text("another\n", encoding="utf-8")
    (repo / "CLAUDE.md").symlink_to("docs/agent.md")
    return repo, owned


class _Swap:
    """Put ``docs2`` where ``docs`` is, and later put ``docs`` back."""

    def __init__(self, repo: Path) -> None:
        self._repo = repo
        self._away = False

    def away(self) -> None:
        if self._away:
            return
        self._away = True
        (self._repo / "docs").rename(self._repo / "docs.away")
        (self._repo / "docs2").rename(self._repo / "docs")

    def back(self) -> None:
        (self._repo / "docs").rename(self._repo / "docs2")
        (self._repo / "docs.away").rename(self._repo / "docs")


def test_a_directory_swapped_away_and_back_around_the_rule_is_still_checked(
    tmp_path: Path,
) -> None:
    """The rule saw ``docs2``; the write would land in ``docs``, a file vox owns."""
    repo, owned = _layout(tmp_path)
    swap = _Swap(repo)

    def asked() -> tuple[Path, ...]:
        swap.away()
        return ()

    def verify(_target: Path) -> None:
        swap.back()

    rule = HostRule(files=(owned,), verify=verify, asked_files=asked)

    with (
        pytest.raises(ValueError, match="a file vox writes"),
        HostLink(repo / "CLAUDE.md", rule).held(create=False),
    ):
        pytest.fail("the held block must not be entered")

    assert owned.read_text(encoding="utf-8") == "vox's own\n"


def test_a_directory_swapped_in_during_the_rule_and_left_is_refused(
    tmp_path: Path,
) -> None:
    repo, _owned = _layout(tmp_path)
    swap = _Swap(repo)
    rule = HostRule(verify=lambda _target: swap.away())

    with (
        pytest.raises(ValueError, match="changed while vox held its lock"),
        HostLink(repo / "CLAUDE.md", rule).held(create=False),
    ):
        pytest.fail("the held block must not be entered")


def test_a_directory_inside_a_vox_directory_is_refused(tmp_path: Path) -> None:
    """A write that would land below vox's own directory is refused."""
    repo = tmp_path / "repo"
    (repo / "vox" / "inner").mkdir(parents=True)
    (repo / "vox" / "inner" / "agent.md").write_text("x\n", encoding="utf-8")
    host = repo / "CLAUDE.md"
    host.symlink_to("vox/inner/agent.md")
    rule = HostRule(directories=(repo / "vox",))

    with (
        pytest.raises(ValueError, match="vox's own directory"),
        HostLink(host, rule).held(create=False),
    ):
        pytest.fail("the held block must not be entered")


def test_a_directory_below_an_owned_one_is_claimed_by_it(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    with (
        PinnedDirectory.opened(tmp_path / "a", create=False) as top,
        PinnedDirectory.opened(tmp_path / "a" / "b", create=False) as below,
    ):
        assert (
            below.claimed_by("x.md", (tmp_path / "a",), root=top.identity)
            == tmp_path / "a"
        )


def test_a_directory_is_claimed_by_itself(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    with PinnedDirectory.opened(tmp_path / "a", create=False) as same:
        assert (
            same.claimed_by("x.md", (tmp_path / "a",), root=same.identity)
            == tmp_path / "a"
        )


def test_a_sibling_and_a_child_do_not_claim_a_directory(tmp_path: Path) -> None:
    (tmp_path / "a" / "child").mkdir(parents=True)
    (tmp_path / "b").mkdir()
    owned = (tmp_path / "b", tmp_path / "a" / "child", tmp_path / "absent")
    with PinnedDirectory.opened(tmp_path / "a", create=False) as parent:
        assert parent.claimed_by("x.md", owned, root=parent.identity) is None


def test_a_member_is_claimed_by_the_entry_not_by_what_a_link_names(
    tmp_path: Path,
) -> None:
    (tmp_path / "real.txt").write_text("x\n", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to("real.txt")
    owned = (tmp_path / "real.txt",)
    with PinnedDirectory.opened(tmp_path, create=False) as directory:
        root = directory.identity
        assert (
            directory.claimed_by("real.txt", owned, root=root) == tmp_path / "real.txt"
        )
        assert directory.claimed_by("link.txt", owned, root=root) is None
        assert directory.claimed_by("absent.txt", owned, root=root) is None

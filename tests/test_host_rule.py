"""Tests for ``HostRule`` and ``NO_RULE``: what a host write may land on."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.host_rule import NO_RULE, HostRule
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.plugins.claude_code.host_link import HostLink


def _linked(tmp_path: Path, target: str) -> HostLink:
    """Return a link for ``CLAUDE.md`` -> *target*, with the rule applied later."""
    (tmp_path / target).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / target).write_text("x\n", encoding="utf-8")
    host = tmp_path / "CLAUDE.md"
    host.symlink_to(target)
    return HostLink(host)


def test_no_rule_has_no_directories_files_or_checks() -> None:
    assert HostRule() == NO_RULE
    assert NO_RULE.directories == ()
    assert NO_RULE.files == ()
    assert NO_RULE.verify is None
    assert NO_RULE.asked_files is None


def test_verify_is_called_with_the_decided_target(tmp_path: Path) -> None:
    seen: list[Path] = []
    link = HostLink(tmp_path / "CLAUDE.md", HostRule(verify=seen.append))
    (tmp_path / "CLAUDE.md").write_text("x\n", encoding="utf-8")

    with (
        PinnedDirectory.opened(tmp_path) as root,
        link.pinned_target(root, create=False),
    ):
        pass

    assert seen == [(tmp_path / "CLAUDE.md")]


def test_a_verify_that_refuses_stops_the_write(tmp_path: Path) -> None:
    def refuse(_target: Path) -> None:
        msg = "tracked"
        raise ValueError(msg)

    link = HostLink(tmp_path / "CLAUDE.md", HostRule(verify=refuse))
    (tmp_path / "CLAUDE.md").write_text("x\n", encoding="utf-8")

    with pytest.raises(ValueError, match="tracked"), link.held(create=False):
        pass


def test_asked_files_are_asked_when_the_rule_is_applied(tmp_path: Path) -> None:
    asked: list[bool] = []
    vox_file = tmp_path / "vox.md"

    def ask() -> tuple[Path, ...]:
        asked.append(True)
        return (vox_file,)

    link = _linked(tmp_path, "vox.md")
    rule_link = HostLink(link.host, HostRule(asked_files=ask))
    assert asked == []

    with (
        pytest.raises(ValueError, match="a file vox writes"),
        rule_link.held(create=False),
    ):
        pass

    assert asked == [True]


def test_directories_refuse_a_target_inside_them(tmp_path: Path) -> None:
    link = _linked(tmp_path, "owned/guide.md")
    rule_link = HostLink(link.host, HostRule(directories=(tmp_path / "owned",)))

    with (
        pytest.raises(ValueError, match="vox's own directory"),
        rule_link.held(create=False),
    ):
        pass

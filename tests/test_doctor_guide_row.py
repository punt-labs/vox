"""Tests for punt_vox.setup.doctor_guide_row.DepositedGuide, on its own."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from punt_vox.setup.doctor_guide_row import DepositedGuide, Freshness
from punt_vox.setup.doctor_result import CheckResult

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_FIX = " — run the fix"


def _source(verdict: Freshness) -> Callable[[], Callable[[Path], Freshness]]:
    return lambda: lambda _path: verdict


def _broken_install_source() -> Callable[[Path], Freshness]:
    raise FileNotFoundError(2, "No such file or directory", "/site-packages/guide.md")


def _row(
    path: Path, verdict: Freshness = Freshness.AGREE, *, strict: bool = True
) -> CheckResult:
    return DepositedGuide(path, "guide", _FIX, _source(verdict), strict=strict).run()


@pytest.fixture
def guide(tmp_path: Path) -> Path:
    path = tmp_path / "CLAUDE.md"
    path.write_text("body\n", encoding="utf-8")
    return path


def test_an_agreeing_guide_passes(guide: Path) -> None:
    row = _row(guide)
    assert (row.symbol, row.message) == ("✓", "guide: up to date")


def test_a_diverging_guide_fails_where_strict(guide: Path) -> None:
    row = _row(guide, Freshness.DIVERGE)
    assert (row.symbol, row.message) == ("✗", f"guide: out of date{_FIX}")


def test_a_diverging_guide_only_warns_where_not_strict(guide: Path) -> None:
    assert _row(guide, Freshness.DIVERGE, strict=False).symbol == "⚠"


def test_an_unstamped_guide_warns_with_the_fix(guide: Path) -> None:
    row = _row(guide, Freshness.UNSTAMPED)
    assert (row.symbol, row.message) == (
        "⚠",
        f"guide: unstamped, freshness unknown{_FIX}",
    )


def test_a_missing_guide_fails_where_strict(tmp_path: Path) -> None:
    row = _row(tmp_path / "CLAUDE.md")
    assert (row.symbol, row.message) == ("✗", f"guide: missing{_FIX}")


def test_a_missing_guide_only_warns_where_not_strict(tmp_path: Path) -> None:
    assert _row(tmp_path / "CLAUDE.md", strict=False).symbol == "⚠"


def test_an_undecodable_guide_keeps_the_fix(tmp_path: Path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.write_bytes(b"\xff\xfe")
    row = _row(path)
    assert (row.symbol, row.message) == ("⚠", f"guide: not valid utf-8{_FIX}")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_an_unreadable_guide_names_the_cause_without_the_fix(guide: Path) -> None:
    guide.chmod(0o000)
    try:
        row = _row(guide)
    finally:
        guide.chmod(0o600)
    assert (row.symbol, row.message) == ("⚠", "guide: unreadable (permission denied)")


def test_a_directory_in_the_way_is_to_be_moved_not_refreshed(tmp_path: Path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.mkdir()
    row = _row(path)
    assert row.message == "guide: CLAUDE.md is a directory — move or remove it"
    assert _FIX not in row.message


def test_a_dangling_link_in_the_way_is_to_be_moved_not_refreshed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "CLAUDE.md"
    path.symlink_to(tmp_path / "nowhere.md")
    row = _row(path)
    assert row.message == "guide: CLAUDE.md is a dangling link — move or remove it"


def test_a_broken_install_outranks_a_missing_guide(tmp_path: Path) -> None:
    row = DepositedGuide(
        tmp_path / "CLAUDE.md", "guide", _FIX, _broken_install_source, strict=True
    ).run()
    assert row.symbol == "✗"
    assert row.message == (
        "guide: packaged asset unreadable (no such file or directory)"
        " — reinstall punt-vox"
    )


def test_a_broken_install_outranks_an_undecodable_guide(tmp_path: Path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.write_bytes(b"\xff\xfe")
    row = DepositedGuide(path, "guide", _FIX, _broken_install_source, strict=True).run()
    assert "reinstall punt-vox" in row.message


def test_a_row_never_names_a_host_path(tmp_path: Path) -> None:
    row = DepositedGuide(
        tmp_path / "CLAUDE.md", "guide", _FIX, _broken_install_source, strict=True
    ).run()
    assert "site-packages" not in row.message
    assert str(tmp_path) not in row.message

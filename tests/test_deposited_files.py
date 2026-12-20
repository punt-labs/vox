"""Tests for the tool-owned files ``enable`` deposits (``DepositedGuide``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.setup.deposited_files import DepositedGuide
from punt_vox.setup.guide_stamp import GuideStamp, GuideStampVerdict

_ASSETS = Path(__file__).resolve().parents[1] / "src" / "punt_vox" / "assets"
_SHIPPED_GUIDE = _ASSETS / "agent-guide.md"


def _guide(tmp_path: Path) -> DepositedGuide:
    return DepositedGuide(tmp_path / ".punt-labs" / "vox" / "CLAUDE.md", tmp_path)


def test_deposit_copies_the_shipped_agent_guide(tmp_path: Path) -> None:
    guide = _guide(tmp_path)
    guide.deposit()
    body = guide.path.read_text(encoding="utf-8")
    assert body.startswith(_SHIPPED_GUIDE.read_text(encoding="utf-8"))


def test_deposit_carries_the_shipped_guide_stamp(tmp_path: Path) -> None:
    guide = _guide(tmp_path)
    guide.deposit()
    digest = GuideStamp(_SHIPPED_GUIDE).packaged_hash()
    assert GuideStamp(_SHIPPED_GUIDE).read(guide.path) == digest


def test_fresh_deposit_verifies(tmp_path: Path) -> None:
    guide = _guide(tmp_path)
    guide.deposit()
    assert guide.verify() is GuideStampVerdict.AGREE


def test_hand_edited_deposit_is_unstamped(tmp_path: Path) -> None:
    guide = _guide(tmp_path)
    guide.path.parent.mkdir(parents=True)
    guide.path.write_text("hand-written guide\n", encoding="utf-8")
    assert guide.verify() is GuideStampVerdict.ABSENT_STAMP


def _missing_asset(tmp_path: Path) -> GuideStamp:
    return GuideStamp(tmp_path / "site-packages" / "agent-guide.md")


def test_deposit_with_missing_asset_names_the_reinstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        GuideStamp, "for_packaged_asset", lambda: _missing_asset(tmp_path)
    )
    with pytest.raises(
        OSError, match=r"missing its agent guide asset \(.+\); reinstall punt-vox$"
    ):
        _guide(tmp_path).deposit()


def test_deposit_with_missing_asset_leaves_the_existing_deposit_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guide = _guide(tmp_path)
    guide.deposit()
    before = guide.path.read_bytes()
    monkeypatch.setattr(
        GuideStamp, "for_packaged_asset", lambda: _missing_asset(tmp_path)
    )
    with pytest.raises(OSError):
        guide.deposit(refresh=True)
    assert guide.path.read_bytes() == before

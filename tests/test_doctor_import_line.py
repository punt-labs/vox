"""Tests for punt_vox.setup.doctor_import_line.ImportLineCheck.

The row's behavior on unreadable, duplicated and absent lines is pinned through
``GuideCheck`` in ``test_doctor_guide.py``; these cover the check on its own.
"""

from __future__ import annotations

from pathlib import Path

from _installers import INSTALLERS

from punt_vox.setup.doctor_import_line import ImportLineCheck
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.refresh_blocker import BlockerReason, RefreshBlocker

_LINE = "@.punt-labs/vox/CLAUDE.md"


def _project(repo: Path) -> RepoEnablement:
    return RepoEnablements(repo, INSTALLERS).scoped("project")


def test_present_line_passes_with_its_label(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text(f"{_LINE}\n", encoding="utf-8")
    row = ImportLineCheck(_project(tmp_path), " (project)", "", None, strict=True).run()
    assert row.message == "import line (project): present in CLAUDE.md"


def test_absent_host_lacks_the_line_and_carries_the_remedy(tmp_path: Path) -> None:
    row = ImportLineCheck(_project(tmp_path), "", " — run it", None, strict=True).run()
    assert row.message == f"import line: CLAUDE.md lacks {_LINE} — run it"


def test_a_host_link_blocker_names_the_cause_not_a_count(tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text(f"{_LINE}\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").symlink_to(outside)
    blocker = RefreshBlocker(BlockerReason.HOST_LINK, contained=False)
    row = ImportLineCheck(
        _project(tmp_path), "", " — unused", blocker, strict=True
    ).run()
    assert row.message == f"import line: CLAUDE.md: {blocker}"
    assert row.symbol == "⚠"


def test_a_contained_blocker_still_lets_the_host_be_audited(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text(f"{_LINE}\n", encoding="utf-8")
    blocker = RefreshBlocker(BlockerReason.OPTED_OUT)
    row = ImportLineCheck(_project(tmp_path), "", "", blocker, strict=True).run()
    assert row.message == "import line: present in CLAUDE.md"

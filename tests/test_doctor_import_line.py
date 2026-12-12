"""Tests for punt_vox.doctor_import_line.ImportLineCheck.

The row's behavior on unreadable, duplicated and absent lines is pinned through
``GuideCheck`` in ``test_doctor_guide.py``; these cover the check on its own.
"""

from __future__ import annotations

from pathlib import Path

from punt_vox.doctor_import_line import ImportLineCheck
from punt_vox.enablement import RepoEnablement

_LINE = "@.punt-labs/vox/CLAUDE.md"


def _project(repo: Path) -> RepoEnablement:
    return RepoEnablement.for_repo(repo, scope="project")


def test_present_line_passes_with_its_label(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text(f"{_LINE}\n", encoding="utf-8")
    row = ImportLineCheck(_project(tmp_path), " (project)", "", strict=True).run()
    assert row.message == "import line (project): present in CLAUDE.md"


def test_absent_host_lacks_the_line_and_carries_the_remedy(tmp_path: Path) -> None:
    row = ImportLineCheck(_project(tmp_path), "", " — run it", strict=True).run()
    assert row.message == f"import line: CLAUDE.md lacks {_LINE} — run it"

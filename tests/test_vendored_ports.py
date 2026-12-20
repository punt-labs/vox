"""Tests that the vendored-subtree adapter satisfies the ports enablement uses.

The annotations are the check: mypy and pyright reject the assignments if
:class:`~punt_vox.setup.vendored_subtree.VendoredSubtree` or its deposit stops
matching :class:`~punt_vox.setup.vendored_ports.VendoredFiles` or
:class:`~punt_vox.setup.vendored_ports.VendoredPlan`. The assertions prove the same
objects work through the port alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.setup.deposited_files import DepositedGuide

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.setup.vendored_ports import VendoredFiles, VendoredPlan


def test_the_subtree_plans_and_applies_through_the_ports(tmp_path: Path) -> None:
    guide = tmp_path / "vox" / "CLAUDE.md"
    files: VendoredFiles = DepositedGuide(guide, tmp_path).subtree()

    plan: VendoredPlan = files.plan(refresh=False)
    plan.apply()

    assert guide in plan.paths
    assert guide.is_file()

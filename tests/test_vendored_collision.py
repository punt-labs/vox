"""Test punt_vox.setup.vendored_collision, the refusals a vendored deposit raises."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _installers import INSTALLERS

from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.vendored_collision import (
    VendoredCollisionError,
    VendoredInventoryError,
)
from punt_vox.setup.vendored_inventory import VendoredInventory

if TYPE_CHECKING:
    from pathlib import Path

_MANIFEST = ".vendored-manifest"


def test_both_refusals_are_value_errors_so_enable_callers_catch_them() -> None:
    assert issubclass(VendoredCollisionError, ValueError)
    assert issubclass(VendoredInventoryError, ValueError)


def test_the_two_refusals_are_distinct() -> None:
    assert not issubclass(VendoredCollisionError, VendoredInventoryError)
    assert not issubclass(VendoredInventoryError, VendoredCollisionError)


def test_an_inventory_listing_a_forbidden_name_raises_the_inventory_refusal() -> None:
    with pytest.raises(VendoredInventoryError, match="refusing to use it"):
        VendoredInventory.parse("../outside\n", "inventory")


def test_an_unlisted_guide_in_the_way_raises_the_collision_refusal(
    tmp_path: Path,
) -> None:
    enablement = RepoEnablements(tmp_path, INSTALLERS).scoped("project")
    enablement.enable()
    (tmp_path / ".punt-labs" / "vox" / _MANIFEST).write_text(
        f"{_MANIFEST}\n", encoding="utf-8"
    )
    with pytest.raises(VendoredCollisionError):
        enablement.enable(refresh=True)


def test_an_inventory_that_is_not_utf8_raises_the_inventory_refusal(
    tmp_path: Path,
) -> None:
    enablement = RepoEnablements(tmp_path, INSTALLERS).scoped("project")
    enablement.enable()
    (tmp_path / ".punt-labs" / "vox" / _MANIFEST).write_bytes(b"\xff\xfe\n")
    with pytest.raises(VendoredInventoryError, match="not valid UTF-8"):
        enablement.enable(refresh=True)

"""Tests for :class:`punt_vox.vendored_inventory.VendoredInventory`."""

from __future__ import annotations

import pytest

from punt_vox.vendored_inventory import VendoredInventory


def test_shipped_lists_the_guide_and_the_inventory() -> None:
    assert VendoredInventory.shipped().names == (".vendored-manifest", "CLAUDE.md")


def test_text_is_one_sorted_name_per_line() -> None:
    assert VendoredInventory.shipped().text() == ".vendored-manifest\nCLAUDE.md\n"


def test_parse_round_trips_text() -> None:
    shipped = VendoredInventory.shipped()
    assert VendoredInventory.parse(shipped.text(), "inv") == shipped


def test_parse_sorts_and_drops_blank_and_repeated_lines() -> None:
    parsed = VendoredInventory.parse("b.md\n\na.md\nb.md\n", "inv")
    assert parsed.names == ("a.md", "b.md")


@pytest.mark.parametrize("entry", ["../x", "a/b", "..", ".", "/abs", "a\\b"])
def test_parse_refuses_anything_but_a_file_name(entry: str) -> None:
    with pytest.raises(ValueError, match=r"'inv' lists .* not a file name in"):
        VendoredInventory.parse(f"CLAUDE.md\n{entry}\n", "inv")


def test_contains_is_by_name() -> None:
    assert "CLAUDE.md" in VendoredInventory.shipped()
    assert "vox.md" not in VendoredInventory.shipped()


def test_dropped_from_names_what_this_lists_and_the_other_does_not() -> None:
    previous = VendoredInventory.parse("CLAUDE.md\nold.md\n.vendored-manifest\n", "p")
    assert previous.dropped_from(VendoredInventory.shipped()) == ("old.md",)


def test_dropped_from_never_names_configuration_or_markers() -> None:
    names = "vox.md\nvox.local.md\nenabled\nopt-out\ndisabled\ncall\nlocal\n"
    previous = VendoredInventory.parse(names, "p")
    assert previous.dropped_from(VendoredInventory.shipped()) == ()

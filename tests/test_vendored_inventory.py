"""Tests for :class:`punt_vox.setup.vendored_inventory.VendoredInventory`."""

from __future__ import annotations

import pytest

from punt_vox.setup.vendored_inventory import VendoredInventory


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
    # Built directly, past parse's refusal, to prove the second line of defence.
    names = ("CALL", "Vox.Local.md", "VOX.md", "disabled", "enabled", "local")
    previous = VendoredInventory(names)
    assert previous.dropped_from(VendoredInventory.shipped()) == ()


@pytest.mark.parametrize(
    "entry",
    [
        "VOX.md",
        "Vox.Local.md",
        "CALL",
        "Enabled",
        "OPT-OUT",
        "LOCAL",
        "vox.md",
        # U+017F LATIN SMALL LETTER LONG S casefolds to "s".
        "di\u017fabled",
    ],
)
def test_parse_refuses_a_name_that_folds_to_protected_state(entry: str) -> None:
    with pytest.raises(ValueError, match="which is vox's own state") as raised:
        VendoredInventory.parse(f"CLAUDE.md\n{entry}\n", "inv")
    assert repr(entry) in str(raised.value)


def test_dropped_from_compares_current_names_exactly() -> None:
    previous = VendoredInventory.parse("claude.md\n.vendored-manifest\n", "p")
    assert previous.dropped_from(VendoredInventory.shipped()) == ("claude.md",)


def test_dropped_from_never_names_the_inventory_under_another_case() -> None:
    previous = VendoredInventory.parse(".VENDORED-MANIFEST\nCLAUDE.md\n", "p")
    assert previous.dropped_from(VendoredInventory.shipped()) == ()


def test_dropped_from_compares_normal_forms_exactly() -> None:
    composed = VendoredInventory(("caf\u00e9.md",))
    decomposed = VendoredInventory.parse("cafe\u0301.md\n", "p")
    assert decomposed.dropped_from(composed) == ("cafe\u0301.md",)


def test_contains_is_exact() -> None:
    assert "claude.md" not in VendoredInventory.shipped()
    assert "cafe\u0301.md" not in VendoredInventory(("caf\u00e9.md",))


def test_with_name_adds_a_name_in_sorted_order() -> None:
    listed = VendoredInventory((".vendored-manifest", "old.md")).with_name("CLAUDE.md")
    assert listed.names == (".vendored-manifest", "CLAUDE.md", "old.md")


@pytest.mark.parametrize("entry", ["gitignore.lock", "vox.md.lock", "CLAUDE.md.LOCK"])
def test_parse_refuses_a_lock_file(entry: str) -> None:
    with pytest.raises(ValueError, match="lock file") as raised:
        VendoredInventory.parse(f"{entry}\n", "inv")
    assert repr(entry) in str(raised.value)


def test_dropped_from_never_names_a_lock_file() -> None:
    previous = VendoredInventory(("gitignore.lock", "old.md"))
    assert previous.dropped_from(VendoredInventory.shipped()) == ("old.md",)


def test_parse_refuses_a_name_longer_than_255_bytes() -> None:
    # 128 two-byte characters: 128 characters, 256 bytes.
    entry = "é" * 128
    with pytest.raises(ValueError, match="'inv' lists a name longer than 255 bytes"):
        VendoredInventory.parse(f"{entry}\n", "inv")


def test_parse_accepts_a_name_of_255_bytes() -> None:
    entry = "a" * 255
    assert VendoredInventory.parse(f"{entry}\n", "inv").names == (entry,)


@pytest.mark.parametrize(
    "entry", ["config.local.yaml", "notes.local", "x.LOCAL.md", "Settings.Local"]
)
def test_parse_refuses_a_local_convention_name(entry: str) -> None:
    """Punt Labs keeps personal data under ``*.local``/``*.local.*`` names."""
    with pytest.raises(ValueError, match="personal data by the local convention"):
        VendoredInventory.parse(f".vendored-manifest\n{entry}\n", "m")


@pytest.mark.parametrize("entry", ["locales.md", "config.locales.yaml", "locality"])
def test_parse_accepts_a_name_that_only_starts_like_local(entry: str) -> None:
    parsed = VendoredInventory.parse(f".vendored-manifest\n{entry}\n", "m")
    assert entry in parsed


def test_dropped_from_never_names_a_local_convention_name() -> None:
    previous = VendoredInventory((".vendored-manifest", "config.local.yaml"))
    assert previous.dropped_from(VendoredInventory.shipped()) == ()

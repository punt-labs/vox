"""Keep the four-ring table equal to the CSV, and the domain ring free of IO.

The per-cell layer tables in ``pyproject.toml`` are oo-ratchet's declared form,
which runs neither the ``domain-io`` nor the ``thick-entry`` check: both need a
layer named ``domain`` or ``entry`` in the fixed four-ring form.
``.punt-labs/oo-ratchet/rings.toml`` restates the rings in that form so
``make check-design-rings`` still gates ``thick-entry``; ``design check`` does
not gate ``domain-io``, so the test below does.
"""

from __future__ import annotations

import csv
import json
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

from oo_ratchet.__main__ import main as oo_ratchet

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
RINGS_TOML = ROOT / ".punt-labs/oo-ratchet/rings.toml"
GRID_CSV = ROOT / "docs/design/package-structure.csv"
RINGS = ("domain", "application", "adapters", "entry")
# The CSV keeps a removed module's row with this target_path; it is in no ring.
DELETED = "deleted"
# The one domain module allowed an IO import: converting between JSON text and
# a mapping touches no file, socket, clock or process, so the Program wire
# codec keeps ``json`` (docs/design/package-structure.md, "The JSON codec
# stays with the values").
DOMAIN_IO = {("src/punt_vox/types_programs/wire.py", "json")}


def _dotted(path: str) -> str:
    parts = list(Path(path).relative_to("src").with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def test_rings_toml_lists_each_ring_of_the_csv() -> None:
    """Every module sits in the ring the CSV gives it, ``testing`` rows included."""
    table = cast(
        "dict[str, list[str]]",
        tomllib.loads(RINGS_TOML.read_text())["tool"]["oo-ratchet"]["layers"],
    )
    expected: dict[str, list[str]] = {ring: [] for ring in RINGS}
    with GRID_CSV.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if row["target_path"] != DELETED:
                expected[row["ring"]].append(_dotted(row["module"]))
    assert {ring: sorted(modules) for ring, modules in table.items()} == {
        ring: sorted(modules) for ring, modules in expected.items()
    }


def test_the_only_domain_io_is_the_wire_codec(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A new IO import in a domain module fails here."""
    monkeypatch.chdir(ROOT)
    code = oo_ratchet(
        ["design", "list", "src/punt_vox/", "--layers", str(RINGS_TOML), "--json"]
    )
    report = json.loads(capsys.readouterr().out)
    found = {
        (finding["path"], finding["symbol"])
        for finding in report["findings"]
        if finding["rule"] == "domain-io"
    }
    assert (code, found) == (0, DOMAIN_IO)

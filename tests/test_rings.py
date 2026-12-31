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

from tools.layer_policy import DELETED, RINGS, ModuleGrid

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
RINGS_TOML = ROOT / ".punt-labs/oo-ratchet/rings.toml"
GRID_CSV = ROOT / "docs/design/package-structure.csv"
# The one domain module meant to keep an IO import: converting between JSON text and
# a mapping touches no file, socket, clock or process, so the Program wire
# codec keeps ``json`` (docs/design/package-structure.md, "The JSON codec
# stays with the values").
WIRE_CODEC = {("src/punt_vox/core/types/programs/wire.py", "json")}
# Imports oo-ratchet 0.19.0 was the first version to count as IO.  Three of these
# modules read or write MP3 files and belong in the adapters ring; the fourth
# imports an exception type.  Remove an entry when its module moves.
MISFILED_IO = {
    ("src/punt_vox/daemon/_audio.py", "pydub"),
    ("src/punt_vox/daemon/programs/audio_file.py", "mutagen"),
    ("src/punt_vox/daemon/programs/audio_file.py", "mutagen.id3"),
    ("src/punt_vox/daemon/programs/audio_file.py", "mutagen.mp3"),
    ("src/punt_vox/daemon/programs/part_tags.py", "mutagen"),
    ("src/punt_vox/daemon/programs/part_tags.py", "mutagen.id3"),
    ("src/punt_vox/mcp/music_faults.py", "websockets.exceptions"),
}
DOMAIN_IO = WIRE_CODEC | MISFILED_IO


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
                expected[row["ring"]].append(ModuleGrid.dotted(row["target_path"]))
    assert {ring: sorted(modules) for ring, modules in table.items()} == {
        ring: sorted(modules) for ring, modules in expected.items()
    }


def test_domain_modules_gain_no_io_import(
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

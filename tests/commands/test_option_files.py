"""Tests for ``OptionFiles`` -- the production opener reads and names the option."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import typer

from punt_vox.cli.option_file import OptionFile

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.cli.commands.option_files import OptionFiles, OptionText


def test_the_production_opener_reads_the_named_file(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    script.write_text('{"turns": []}\n', encoding="utf-8")
    files: OptionFiles = OptionFile
    reader: OptionText = files(script, "--script")
    assert reader.text() == '{"turns": []}\n'


def test_the_production_opener_names_the_option_when_the_file_is_missing(
    tmp_path: Path,
) -> None:
    files: OptionFiles = OptionFile
    reader = files(tmp_path / "absent.json", "--brief")
    with pytest.raises(typer.BadParameter, match="Cannot read --brief file"):
        reader.text()

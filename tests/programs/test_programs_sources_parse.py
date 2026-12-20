"""Every module under the programs package parses and imports."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

import punt_vox.daemon.programs as programs

_ROOT = Path(programs.__file__).parent
_SOURCES = sorted(_ROOT.rglob("*.py"))


@pytest.mark.parametrize("path", _SOURCES, ids=lambda p: str(p.relative_to(_ROOT)))
def test_source_parses(path: Path) -> None:
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


@pytest.mark.parametrize("path", _SOURCES, ids=lambda p: str(p.relative_to(_ROOT)))
def test_module_imports(path: Path) -> None:
    parts = path.relative_to(_ROOT).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    importlib.import_module(".".join((programs.__name__, *parts)))

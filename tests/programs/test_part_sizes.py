"""Tests for the ``PartSizes`` protocol.

The ``music get`` value objects size parts through this role. The daemon wires
in an album directory's containment root, so these tests pin that it fills the
role and keeps the role's contract: a size for a regular file, a distinct
``FileNotFoundError`` for an absent one, ``ValueError`` for an unsafe name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.part_sizes import PartSizes

if TYPE_CHECKING:
    from pathlib import Path


def _sizes(album: Path) -> PartSizes:
    """Return the daemon's containment root typed only as the role sees it."""
    return ContainmentRoot(album, "part name")


def test_sizes_a_part_file(tmp_path: Path) -> None:
    (tmp_path / "001.mp3").write_bytes(b"audio")
    assert _sizes(tmp_path).regular_file_size("001.mp3") == 5


def test_an_absent_part_is_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        _sizes(tmp_path).regular_file_size("001.mp3")


def test_an_unsafe_part_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _sizes(tmp_path).regular_file_size("../001.mp3")

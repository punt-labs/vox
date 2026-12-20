"""Tests for punt_vox.core.bare_name -- the structural gate on a bare filename."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.bare_name import BareName


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("", "must not be empty"),
        ("a\x00b", "must not contain a NUL byte"),
        ("/etc/passwd", "must not be absolute"),
        ("\\\\host\\share", "must not be absolute"),
        ("C:\\x", "must not contain a path separator"),
        ("a/b", "must not contain a path separator"),
        ("..", "must be a filename, not '.' or '..'"),
        ("a\nb", "must not contain a non-printable character"),
    ],
)
def test_an_illegal_name_is_refused_with_its_reason(name: str, reason: str) -> None:
    with pytest.raises(ValueError, match=f"^part name {reason}$"):
        BareName(name, "part name")


def test_a_bare_name_joins_onto_a_root(tmp_path: Path) -> None:
    assert tmp_path / BareName("001.mp3", "part name") == tmp_path / "001.mp3"

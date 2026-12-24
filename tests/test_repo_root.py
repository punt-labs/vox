"""Tests for punt_vox.core.types.repo_root -- one spelling of a client's repo."""

from __future__ import annotations

import pytest

from punt_vox.core.types.repo_root import RepoRoot


@pytest.mark.parametrize("text", ["/work/a", "/work/a/", "//work/./a", "/work/b/../a"])
def test_every_spelling_of_a_root_is_one_path(text: str) -> None:
    assert RepoRoot(text).normalized == "/work/a"


@pytest.mark.parametrize("text", ["", "work/a", "./a", "~/a"])
def test_a_path_that_is_not_absolute_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="absolute"):
        RepoRoot(text)

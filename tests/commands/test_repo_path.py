"""Tests for ``RepoPath`` -- a worker CLI PATH and the fields voxd is sent."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.cli.commands.repo_path import RepoPath

if TYPE_CHECKING:
    from pathlib import Path

_UNRESOLVABLE = "~no-such-user-for-this-test/repo"


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_path_is_refused(blank: str) -> None:
    with pytest.raises(ValueError, match="PATH must not be blank"):
        RepoPath(blank)


def test_allow_sends_the_resolved_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert RepoPath(".").allow_fields() == {"project": str(tmp_path.resolve())}


def test_allow_refuses_a_path_this_host_cannot_resolve() -> None:
    with pytest.raises(ValueError, match="cannot resolve PATH: ~no-such-user"):
        RepoPath(_UNRESOLVABLE).allow_fields()


def test_disallow_carries_the_spelling_only_when_it_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    resolved = str(tmp_path.resolve())
    assert RepoPath(".").disallow_fields() == {"project": resolved, "spelling": "."}
    assert RepoPath(resolved).disallow_fields() == {"project": resolved}


def test_disallow_sends_unresolvable_text_as_the_project() -> None:
    assert RepoPath(_UNRESOLVABLE).disallow_fields() == {"project": _UNRESOLVABLE}

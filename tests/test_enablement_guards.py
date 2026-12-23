"""The guard ports of enablement, driven through the adapters that implement them.

Each test holds the adapter by its port type, so the type checkers prove the
adapter satisfies the port and the run proves the port's contract holds.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from _host_tools import GIT

from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.personal_target_guard import PersonalTargetGuard

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.setup.enablement_guards import GitignoreFile, PersonalGuard


def _git_repo(path: Path) -> Path:
    subprocess.run([GIT, "init", "-q", str(path)], check=True)
    return path


def test_the_gitignore_gains_vox_rules_once(tmp_path: Path) -> None:
    gitignore: GitignoreFile = VoxGitignore(tmp_path)

    gitignore.refuse_unwritable()
    assert gitignore.ensure() is True
    assert gitignore.ensure() is False


@pytest.mark.subprocess
def test_the_guard_ignores_a_personal_target_before_it_is_written(
    tmp_path: Path,
) -> None:
    repo = _git_repo(tmp_path)
    guard: PersonalGuard = PersonalTargetGuard(repo)
    target = repo / "CLAUDE.local.md"

    guard.verify(target)

    assert guard.exclude_file() == repo / ".git" / "info" / "exclude"
    assert "CLAUDE.local.md" in guard.exclude_file().read_text(encoding="utf-8")


@pytest.mark.subprocess
def test_the_guard_refuses_a_tracked_target(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path)
    target = repo / "CLAUDE.local.md"
    target.write_text("mine\n", encoding="utf-8")
    subprocess.run([GIT, "-C", str(repo), "add", target.name], check=True)
    guard: PersonalGuard = PersonalTargetGuard(repo)

    with pytest.raises(ValueError, match="tracked"):
        guard.refuse_unfixable(target)

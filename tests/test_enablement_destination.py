"""Personal enable applies its policy to the destination decided under the lock.

The checks before the lock look at the destination the host links to at that
moment. A host link swapped while the lock is awaited names another file; it is
held to the same rules: not vox's own file, not tracked, not unignored.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _git_sandbox import commit_all, git
from _installers import INSTALLERS
from _vox_repos import init_repo_with_baseline

from punt_vox.core.sibling_lock import SiblingLock
from punt_vox.setup.enablement_wiring import RepoEnablements

_HOST = "CLAUDE.local.md"


def _repo(tmp_path: Path) -> Path:
    """Return a repo whose host links to an ignored file, and one tracked file."""
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo_with_baseline(repo)
    (repo / "tracked.md").write_text("# tracked\n", encoding="utf-8")
    commit_all(repo)
    (repo / "ignored.md").write_text("# ignored\n", encoding="utf-8")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write("/ignored.md\n")
    (repo / _HOST).symlink_to("ignored.md")
    return repo


def _swap_the_host_link_once_locked(
    monkeypatch: pytest.MonkeyPatch, repo: Path, target: str
) -> None:
    """Relink the host to *target* when its lock is taken."""
    real_acquire = SiblingLock._acquire
    done: list[bool] = []

    def relink(self: SiblingLock, lock: int) -> None:
        real_acquire(self, lock)
        if self.path.name == f".{_HOST}.punt-import.lock" and not done:
            done.append(True)
            (repo / _HOST).unlink()
            (repo / _HOST).symlink_to(target)

    monkeypatch.setattr(SiblingLock, "_acquire", relink)


@pytest.mark.subprocess
def test_a_host_link_swapped_to_a_tracked_file_under_the_lock_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    _swap_the_host_link_once_locked(monkeypatch, repo, "tracked.md")

    with pytest.raises(ValueError, match="tracked"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()

    assert (repo / "tracked.md").read_text(encoding="utf-8") == "# tracked\n"


@pytest.mark.subprocess
def test_a_host_link_swapped_to_a_file_vox_writes_under_the_lock_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    _swap_the_host_link_once_locked(monkeypatch, repo, ".punt-labs/local/vox/CLAUDE.md")

    with pytest.raises(ValueError, match="vox's own directory"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()

    guide = repo / ".punt-labs" / "local" / "vox" / "CLAUDE.md"
    assert (
        "@.punt-labs/local/vox/CLAUDE.md"
        not in guide.read_text(encoding="utf-8").splitlines()
    )


@pytest.mark.subprocess
def test_a_file_staged_while_the_lock_is_awaited_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tracked-file check under the lock reads the index afresh."""
    repo = _repo(tmp_path)
    real_acquire = SiblingLock._acquire
    done: list[bool] = []

    def stage_then_acquire(self: SiblingLock, lock: int) -> None:
        real_acquire(self, lock)
        if self.path.name == f".{_HOST}.punt-import.lock" and not done:
            done.append(True)
            git(repo, "add", "-f", "ignored.md")

    monkeypatch.setattr(SiblingLock, "_acquire", stage_then_acquire)

    with pytest.raises(ValueError, match="tracked"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()

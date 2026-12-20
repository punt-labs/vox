"""Enable and disable never write through a host link that leaves its directory.

A ``CLAUDE.md`` or ``CLAUDE.local.md`` that is a symlink is followed only when
its target lies in the host's own directory or below it. Any other link is
refused before a single file changes, settings included, with an error that
names the resolved target with control characters escaped.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _installers import INSTALLERS
from _vox_repos import init_repo_with_baseline

from punt_vox.core.enablement_status import EnablementScope
from punt_vox.setup.enablement_wiring import RepoEnablements

if TYPE_CHECKING:
    from collections.abc import Callable

_HOSTS: tuple[tuple[EnablementScope, str], ...] = (
    ("project", "CLAUDE.md"),
    ("local", "CLAUDE.local.md"),
)
_VICTIM_TEXT = "# victim\nexport SECRET=1\n"


def _repo(tmp_path: Path) -> Path:
    """Return a git repository one level below *tmp_path*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    return init_repo_with_baseline(repo)


def _snapshot(root: Path) -> dict[str, bytes]:
    """Return every regular file under *root* (outside ``.git``) and its bytes."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if ".git" not in path.relative_to(root).parts
        and path.is_file()
        and not path.is_symlink()
    }


def _refusal(action: Callable[[], object]) -> str:
    """Run *action* and return its ``ValueError`` message, or "" when it succeeds.

    The caller checks the files first, so a missing refusal fails on the
    rewritten file rather than on the absent exception.
    """
    try:
        action()
    except ValueError as exc:
        return str(exc)
    return ""


def _ignore(repo: Path, path: str) -> None:
    """Exclude *path* from git so the personal-scope guard accepts it."""
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write(f"/{path}\n")


def _escaping_link(tmp_path: Path, repo: Path, host: str) -> Path:
    """Link *host* in *repo* to a file beside the repository and return the file."""
    victim = tmp_path / "victim.txt"
    victim.write_text(_VICTIM_TEXT, encoding="utf-8")
    (repo / host).symlink_to(Path("..") / "victim.txt")
    return victim


@pytest.mark.parametrize(("scope", "host"), _HOSTS)
def test_enable_refuses_a_host_link_outside_its_directory(
    tmp_path: Path, scope: EnablementScope, host: str
) -> None:
    repo = _repo(tmp_path)
    victim = _escaping_link(tmp_path, repo, host)
    before = _snapshot(repo)

    message = _refusal(RepoEnablements(repo, INSTALLERS).scoped(scope).enable)

    assert victim.read_text(encoding="utf-8") == _VICTIM_TEXT
    assert _snapshot(repo) == before
    assert (repo / host).is_symlink()
    assert "links outside its directory" in message
    assert repr(str(victim.resolve())) in message


@pytest.mark.parametrize(("scope", "host"), _HOSTS)
def test_disable_refuses_a_host_link_outside_its_directory_before_any_change(
    tmp_path: Path, scope: EnablementScope, host: str
) -> None:
    repo = _repo(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped(scope).enable()
    imported = (repo / host).read_text(encoding="utf-8")
    (repo / host).unlink()
    victim = tmp_path / "victim.txt"
    victim.write_text(imported, encoding="utf-8")
    (repo / host).symlink_to(Path("..") / "victim.txt")
    before = _snapshot(repo)

    message = _refusal(RepoEnablements(repo, INSTALLERS).scoped(scope).disable)

    assert victim.read_text(encoding="utf-8") == imported
    assert _snapshot(repo) == before
    assert "links outside its directory" in message


def test_refusal_escapes_control_characters_in_the_target(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "evil\x1b[2Jname"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_text(_VICTIM_TEXT, encoding="utf-8")
    (repo / "CLAUDE.md").symlink_to(victim)

    message = _refusal(RepoEnablements(repo, INSTALLERS).scoped("project").enable)

    assert victim.read_text(encoding="utf-8") == _VICTIM_TEXT
    assert "\x1b" not in message
    assert "\\x1b[2Jname" in message


@pytest.mark.parametrize(("scope", "host"), _HOSTS)
@pytest.mark.parametrize("target", ["AGENTS.md", "docs/AGENTS.md"])
def test_a_host_link_inside_its_directory_is_written_through_and_kept(
    tmp_path: Path, scope: EnablementScope, host: str, target: str
) -> None:
    repo = _repo(tmp_path)
    real = repo / target
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("# agents\n", encoding="utf-8")
    (repo / host).symlink_to(Path(target))
    if scope == "local":
        _ignore(repo, target)
    enablement = RepoEnablements(repo, INSTALLERS).scoped(scope)

    enablement.enable()

    assert (repo / host).is_symlink()
    assert (
        enablement.import_writer.import_line
        in real.read_text(encoding="utf-8").splitlines()
    )
    assert (repo / f".{host}.punt-import.lock").exists()
    assert not (real.parent / f".{real.name}.punt-import.lock").exists()

    enablement.disable()

    assert (repo / host).is_symlink()
    assert real.read_text(encoding="utf-8") == "# agents\n"


@pytest.mark.parametrize(("scope", "host"), _HOSTS)
@pytest.mark.parametrize("target", ["docs", "."])
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_a_host_link_to_a_directory_is_refused_before_any_change(
    tmp_path: Path, scope: EnablementScope, host: str, target: str, action: str
) -> None:
    repo = _repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "keep.md").write_text("# keep\n", encoding="utf-8")
    (repo / host).symlink_to(target)
    before = _snapshot(tmp_path)

    message = _refusal(getattr(RepoEnablements(repo, INSTALLERS).scoped(scope), action))

    assert _snapshot(tmp_path) == before
    assert "not a regular file" in message
    assert repr(str((repo / target).resolve())) in message


@pytest.mark.parametrize(("scope", "host"), _HOSTS)
def test_a_dangling_chain_climbing_through_a_directory_link_is_refused(
    tmp_path: Path, scope: EnablementScope, host: str
) -> None:
    repo = _repo(tmp_path)
    (repo / "e").mkdir()
    (repo / "d").symlink_to(Path("e") / "missing" / "..")
    (repo / host).symlink_to(Path("d") / "new.md")
    if scope == "local":
        _ignore(repo, "e/new.md")
    before = _snapshot(tmp_path)

    message = _refusal(RepoEnablements(repo, INSTALLERS).scoped(scope).enable)

    assert _snapshot(tmp_path) == before
    assert "dangling link whose chain contains '..'" in message

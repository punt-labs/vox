"""Tests for the ``.gitignore`` rule writer."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from punt_vox.core import gitignore_entry
from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.ignore_text import with_ignore_rules

if TYPE_CHECKING:
    from pathlib import Path

_ENTRY = ".punt-labs/**/*.local.*"
_LOCK_RULES = (
    ".punt-labs/local/",
    "CLAUDE.local.md",
    ".claude/settings.local.json",
    ".*.punt-import.lock",
)
_RULES = (_ENTRY, *_LOCK_RULES)


def _host(tmp_path: Path) -> Path:
    return tmp_path / ".gitignore"


def test_ensure_creates_missing_gitignore(tmp_path: Path) -> None:
    assert VoxGitignore(tmp_path).ensure() is True
    assert (
        _host(tmp_path).read_bytes()
        == b"\n".join(rule.encode() for rule in _RULES) + b"\n"
    )


@pytest.mark.parametrize(
    ("original", "appended_eol"),
    [(b"dist/", b"\n"), (b"dist/\r", b"\n"), (b"# host\r\ndist/\r", b"\r\n")],
)
def test_ensure_terminates_an_unterminated_last_rule(
    tmp_path: Path, original: bytes, appended_eol: bytes
) -> None:
    _host(tmp_path).write_bytes(original)
    VoxGitignore(tmp_path).ensure()
    rules = appended_eol.join(rule.encode() for rule in _RULES)
    assert _host(tmp_path).read_bytes() == original + b"\n" + rules + appended_eol


@pytest.mark.parametrize("existing", [_ENTRY, f"/{_ENTRY}", f"{_ENTRY}  "])
def test_ensure_is_a_noop_when_listed(tmp_path: Path, existing: str) -> None:
    original = "\n".join(("dist/", existing, *_LOCK_RULES, ""))
    _host(tmp_path).write_text(original, encoding="utf-8")
    assert VoxGitignore(tmp_path).ensure() is False
    assert _host(tmp_path).read_text(encoding="utf-8") == original


def test_ensure_adds_the_entry_after_a_leading_space_variant(tmp_path: Path) -> None:
    _host(tmp_path).write_text(f" {_ENTRY}\n", encoding="utf-8")
    assert VoxGitignore(tmp_path).ensure() is True
    text = _host(tmp_path).read_text(encoding="utf-8")
    assert text.splitlines() == [f" {_ENTRY}", *_RULES]


def test_ensure_refuses_a_symlinked_host(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    _host(tmp_path).symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        VoxGitignore(tmp_path).ensure()
    assert outside.read_text(encoding="utf-8") == "keep\n"


def test_ensure_appends_only_missing_rules(tmp_path: Path) -> None:
    original = f"/{_ENTRY}  \r\n.*.punt-import.lock\r\nnode_modules/"
    _host(tmp_path).write_bytes(original.encode())
    entries = VoxGitignore(tmp_path)
    assert entries.ensure() is True
    assert entries.ensure() is False
    appended = (
        "\r\n.punt-labs/local/\r\nCLAUDE.local.md\r\n.claude/settings.local.json\r\n"
    )
    assert _host(tmp_path).read_bytes() == (original + appended).encode()


def test_ensure_names_a_host_that_is_not_utf8(tmp_path: Path) -> None:
    """The codec's own message names no file; the error raised here does."""
    original = b"# user rules\ncaf\xe9/\n"
    _host(tmp_path).write_bytes(original)
    with pytest.raises(UnicodeDecodeError) as failure:
        VoxGitignore(tmp_path).ensure()
    assert str(_host(tmp_path)) in str(failure.value)
    assert "not valid UTF-8" in str(failure.value)
    assert _host(tmp_path).read_bytes() == original


def test_for_exclude_adds_the_rules_to_that_file_under_its_sibling_lock(
    tmp_path: Path,
) -> None:
    exclude = tmp_path / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True)
    exclude.write_text("*.log\n")
    assert VoxGitignore.for_exclude(exclude, tmp_path).ensure() is True
    assert exclude.read_text().splitlines() == ["*.log", *_RULES]
    assert (exclude.parent / ".exclude.punt-import.lock").is_file()
    assert VoxGitignore.for_exclude(exclude, tmp_path).ensure() is False
    assert not _host(tmp_path).exists()


def test_ensure_never_writes_through_a_link_planted_after_the_read(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("not vox's file\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    _host(repo).write_text("dist/\n")

    def plant_then_merge(text: str, rules: tuple[str, ...]) -> str:
        _host(repo).unlink()
        _host(repo).symlink_to(outside)
        return with_ignore_rules(text, rules)

    with (
        patch.object(gitignore_entry, "with_ignore_rules", plant_then_merge),
        pytest.raises(ValueError, match="symlink"),
    ):
        VoxGitignore(repo).ensure()

    assert outside.read_text() == "not vox's file\n"


def test_ensure_keeps_a_read_only_hosts_mode(tmp_path: Path) -> None:
    _host(tmp_path).write_text("dist/\n")
    _host(tmp_path).chmod(0o444)
    assert VoxGitignore(tmp_path).ensure() is True
    assert _host(tmp_path).stat().st_mode & 0o777 == 0o444
    assert _ENTRY in _host(tmp_path).read_text().splitlines()


def test_withdrawing_after_the_git_directory_became_a_link_says_it_is_one(
    tmp_path: Path,
) -> None:
    """The refusal names ``.git`` and says it is a symlink, not just a bad path."""
    repo = tmp_path / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "info").mkdir(parents=True)
    writer = VoxGitignore.for_exclude(repo / ".git" / "info" / "exclude", repo)
    assert writer.ensure() is True
    (repo / ".git").rename(repo / ".git.moved")
    (repo / ".git").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match=r"\.git is a symlink; refusing to follow it"):
        writer.withdraw()

"""Tests for the bare ``@``-import writer (``ClaudeMdImport``)."""

from __future__ import annotations

import fcntl
import os
import re
import stat
from pathlib import Path

import pytest

from punt_vox.core.sibling_lock import SiblingLock
from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport

_REPO = "@.punt-labs/vox/CLAUDE.md"


def _host(tmp_path: Path) -> Path:
    return tmp_path / "CLAUDE.md"


def _writer(tmp_path: Path, import_line: str = _REPO) -> ClaudeMdImport:
    return ClaudeMdImport(_host(tmp_path), import_line)


# ---------------------------------------------------------------------------
# register — append-if-absent, idempotent (AppendImport 0->1->1)
# ---------------------------------------------------------------------------


def test_register_creates_file_with_bare_line(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    assert writer.register() is True
    text = _host(tmp_path).read_text(encoding="utf-8")
    assert text == f"{_REPO}\n"


def test_register_appends_to_existing_content(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("# my rules\n\nkeep me\n", encoding="utf-8")
    assert _writer(tmp_path).register() is True
    assert host.read_text(encoding="utf-8") == f"# my rules\n\nkeep me\n{_REPO}\n"


def test_second_register_is_a_no_op(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    assert writer.register() is True
    first = _host(tmp_path).read_text(encoding="utf-8")
    mtime = _host(tmp_path).stat().st_mtime_ns
    # AppendImport is 0->1->1: the second enable adds nothing and rewrites nothing.
    assert writer.register() is False
    assert _host(tmp_path).read_text(encoding="utf-8") == first
    assert _host(tmp_path).stat().st_mtime_ns == mtime


def test_register_only_ever_writes_one_line(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    writer.register()
    writer.register()
    writer.register()
    text = _host(tmp_path).read_text(encoding="utf-8")
    assert text.count(_REPO) == 1


def test_no_trailing_whitespace_and_separated_from_last_line(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    # No final newline: register must add a separator so the import is not glued
    # to the user's last line.
    host.write_text("last line no newline", encoding="utf-8")
    assert _writer(tmp_path).register() is True
    assert host.read_text(encoding="utf-8") == f"last line no newline\n{_REPO}\n"


def test_occurrences_reflect_presence(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    assert (writer.occurrences() > 0) is False
    writer.register()
    assert (writer.occurrences() > 0) is True
    writer.prune()
    assert (writer.occurrences() > 0) is False


# ---------------------------------------------------------------------------
# prune — remove every match (RemoveImport 2->0)
# ---------------------------------------------------------------------------


def test_prune_removes_the_line(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    writer.register()
    assert writer.prune() is True
    assert _host(tmp_path).read_text(encoding="utf-8") == ""


def test_prune_absent_line_is_a_no_op(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("# rules\n", encoding="utf-8")
    assert _writer(tmp_path).prune() is False
    assert host.read_text(encoding="utf-8") == "# rules\n"


def test_prune_missing_file_is_a_no_op(tmp_path: Path) -> None:
    writer = _writer(tmp_path)
    assert writer.prune() is False
    assert not _host(tmp_path).exists()


def test_prune_collapses_a_preexisting_duplicate(tmp_path: Path) -> None:
    # A racing or non-conformant writer could leave two copies; disable heals it
    # (RemoveImport 2->0). register never grows a duplicate on its own, so this
    # duplicate is planted directly.
    host = tmp_path / "CLAUDE.md"
    host.write_text(f"# rules\n{_REPO}\nmore\n{_REPO}\n", encoding="utf-8")
    assert _writer(tmp_path).prune() is True
    assert host.read_text(encoding="utf-8") == "# rules\nmore\n"


def test_prune_keeps_unrelated_imports(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text(f"@~/other.md\n{_REPO}\n", encoding="utf-8")
    assert _writer(tmp_path).prune() is True
    assert host.read_text(encoding="utf-8") == "@~/other.md\n"


# ---------------------------------------------------------------------------
# code blocks — a fenced or indented copy is inert
# ---------------------------------------------------------------------------


def test_fenced_line_is_not_matched_or_pruned(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    fenced = f"# doc\n\n```\n{_REPO}\n```\n"
    host.write_text(fenced, encoding="utf-8")
    writer = _writer(tmp_path)
    # The only occurrence is fenced, so it is invisible to the writer.
    assert (writer.occurrences() > 0) is False
    assert writer.prune() is False
    assert host.read_text(encoding="utf-8") == fenced
    # register appends a real top-level line, leaving the inert fenced copy.
    assert writer.register() is True
    text = host.read_text(encoding="utf-8")
    assert text == f"{fenced}{_REPO}\n"
    assert text.count(_REPO) == 2


def test_indented_line_is_not_matched_or_pruned(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    indented = f"# doc\n\n    {_REPO}\n"
    host.write_text(indented, encoding="utf-8")
    writer = _writer(tmp_path)
    assert (writer.occurrences() > 0) is False
    assert writer.prune() is False
    assert writer.register() is True
    assert host.read_text(encoding="utf-8") == f"{indented}{_REPO}\n"


def test_import_after_a_dangling_opener_is_inert(tmp_path: Path) -> None:
    # Claude Code's lexer runs an unclosed fence to EOF, so this import loads
    # nothing: it is not registered, and prune leaves the user's text alone.
    host = tmp_path / "CLAUDE.md"
    text = f"# rules\n\n```text\ndangling\n{_REPO}\n"
    host.write_text(text, encoding="utf-8")
    writer = _writer(tmp_path)
    assert (writer.occurrences() > 0) is False
    assert writer.prune() is False
    assert host.read_text(encoding="utf-8") == text


def test_register_refuses_to_append_into_an_open_fence(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("```text\ndangling\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unclosed code fence"):
        _writer(tmp_path).register()
    assert host.read_text(encoding="utf-8") == "```text\ndangling\n"


# ---------------------------------------------------------------------------
# byte-preserving, host EOL for the appended line (LF / CRLF / lone-CR)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host_bytes",
    [
        pytest.param(b"# rules\n\nkeep me\n", id="lf"),
        pytest.param(b"# a\n# b\n\n# c\n", id="lf-multi"),
        pytest.param(b"# rules\r\n\r\nkeep me\r\n", id="crlf"),
        pytest.param(b"# a\r\n# b\r\n\r\n# c\r\n", id="crlf-multi"),
        pytest.param(b"# rules\rkeep me\r", id="cr"),
        pytest.param(b"# a\r# b\r\r# c\r", id="cr-multi"),
    ],
)
def test_register_then_prune_is_byte_identical(
    tmp_path: Path, host_bytes: bytes
) -> None:
    # Every byte outside the single import line is identical before and after a
    # register->prune round-trip, whatever the host's line endings. read/write
    # never apply universal-newline translation, so a Windows- or old-Mac-authored
    # CLAUDE.md is restored exactly.
    host = tmp_path / "CLAUDE.md"
    host.write_bytes(host_bytes)
    writer = _writer(tmp_path)
    assert writer.register() is True
    assert writer.prune() is True
    assert host.read_bytes() == host_bytes


@pytest.mark.parametrize(
    ("host_bytes", "eol"),
    [
        pytest.param(b"# rules\n", b"\n", id="lf"),
        pytest.param(b"# rules\r\n", b"\r\n", id="crlf"),
        pytest.param(b"# rules\r", b"\r", id="cr"),
    ],
)
def test_appended_line_uses_host_eol(
    tmp_path: Path, host_bytes: bytes, eol: bytes
) -> None:
    # The appended import uses the host's existing EOL, so it matches the
    # surrounding endings and stays terminator-insensitively matchable on re-run.
    host = tmp_path / "CLAUDE.md"
    host.write_bytes(host_bytes)
    assert _writer(tmp_path).register() is True
    after = host.read_bytes()
    assert after == host_bytes + _REPO.encode() + eol


def test_crlf_host_is_matched_and_pruned(tmp_path: Path) -> None:
    # A CRLF host leaves the import line as ``...CLAUDE.md\r``. Matching must be
    # terminator-insensitive, or the trailing ``\r`` defeats a byte-exact compare
    # -- register would duplicate and prune would silently fail.
    host = tmp_path / "CLAUDE.md"
    host.write_bytes(f"# rules\r\n{_REPO}\r\n".encode())
    writer = _writer(tmp_path)
    assert (writer.occurrences() > 0) is True
    assert writer.register() is False
    assert writer.prune() is True
    assert host.read_bytes() == b"# rules\r\n"


# ---------------------------------------------------------------------------
# symlinked host (dotfile managers), atomic write, mode
# ---------------------------------------------------------------------------


def test_symlink_host_is_updated_and_link_preserved(tmp_path: Path) -> None:
    # CLAUDE.md -> docs/AGENTS.md: the writer follows a link that stays in the
    # host's directory and rewrites the real file, never clobbering the link.
    real = tmp_path / "docs" / "AGENTS.md"
    real.parent.mkdir()
    real.write_text("# rules\n\nkeep me\n", encoding="utf-8")
    link = tmp_path / "CLAUDE.md"
    link.symlink_to(Path("docs") / "AGENTS.md")

    writer = ClaudeMdImport(link, _REPO)
    assert writer.register() is True

    assert link.is_symlink()
    assert link.readlink() == Path("docs") / "AGENTS.md"
    real_text = real.read_text(encoding="utf-8")
    assert "keep me" in real_text
    assert real_text.endswith(f"{_REPO}\n")
    assert list(link.parent.glob(".*.tmp")) == []
    assert list(real.parent.glob(".*.tmp")) == []


def _store_link(tmp_path: Path) -> tuple[Path, Path]:
    """Link ``.claude/CLAUDE.md`` to a file in a sibling store; return both."""
    real = tmp_path / "store" / "CLAUDE.md"
    real.parent.mkdir()
    real.write_text("# rules\n\nkeep me\n", encoding="utf-8")
    link = tmp_path / ".claude" / "CLAUDE.md"
    link.parent.mkdir()
    link.symlink_to(real)
    return link, real


@pytest.mark.parametrize("operation", ["register", "prune"])
def test_symlink_host_outside_its_directory_is_refused(
    tmp_path: Path, operation: str
) -> None:
    link, real = _store_link(tmp_path)
    if operation == "prune":
        real.write_text(f"keep me\n{_REPO}\n", encoding="utf-8")
    before = real.read_bytes()
    writer = ClaudeMdImport(link, _REPO)

    with pytest.raises(ValueError, match="links outside its directory"):
        getattr(writer, operation)()

    assert real.read_bytes() == before
    assert link.is_symlink()
    assert not (link.parent / f".{link.name}.punt-import.lock").exists()


def test_ensure_contained_refuses_an_escaping_link(tmp_path: Path) -> None:
    link, real = _store_link(tmp_path)
    writer = ClaudeMdImport(link, _REPO)
    with pytest.raises(ValueError, match=re.escape(repr(str(real)))):
        writer.ensure_contained((), "enable")


def test_ensure_contained_refuses_a_link_into_a_deposit(tmp_path: Path) -> None:
    deposit = tmp_path / ".punt-labs" / "vox"
    deposit.mkdir(parents=True)
    (deposit / "CLAUDE.md").write_text("# guide\n", encoding="utf-8")
    link = tmp_path / "CLAUDE.md"
    link.symlink_to(".punt-labs/vox/CLAUDE.md")
    writer = ClaudeMdImport(link, _REPO)
    with pytest.raises(
        ValueError, match=r"'CLAUDE\.md' links into vox's own directory"
    ):
        writer.ensure_contained((deposit,), "enable")


def test_ensure_contained_accepts_a_link_beside_a_deposit(tmp_path: Path) -> None:
    deposit = tmp_path / ".punt-labs" / "vox"
    (tmp_path / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
    link = tmp_path / "CLAUDE.md"
    link.symlink_to("AGENTS.md")
    ClaudeMdImport(link, _REPO).ensure_contained((deposit,), "enable")


def test_lock_is_named_from_the_host_path_as_written(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
    link = tmp_path / "CLAUDE.md"
    link.symlink_to("AGENTS.md")
    writer = ClaudeMdImport(link, _REPO)

    writer.register()

    assert (tmp_path / ".CLAUDE.md.punt-import.lock").exists()
    assert not (tmp_path / ".AGENTS.md.punt-import.lock").exists()


def test_new_host_takes_the_umasked_mode(tmp_path: Path) -> None:
    before = os.umask(0o022)
    try:
        assert _writer(tmp_path).register() is True
    finally:
        os.umask(before)
    assert stat.S_IMODE(_host(tmp_path).stat().st_mode) == 0o644


def test_existing_host_mode_is_preserved(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("# rules\n", encoding="utf-8")
    host.chmod(0o600)
    assert _writer(tmp_path).register() is True
    assert stat.S_IMODE(host.stat().st_mode) == 0o600


def test_write_uses_temp_then_replace_not_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text("# original\n", encoding="utf-8")
    seen: dict[str, str] = {}
    real_replace = os.replace

    def spy_replace(src: str, dst: str, **kwargs: int) -> None:
        seen["src"], seen["dst"] = src, dst
        real_replace(src, dst, **kwargs)

    monkeypatch.setattr("punt_vox.core.pinned_directory.os.replace", spy_replace)
    assert _writer(tmp_path).register() is True
    # The rename source is a temp beside the host; the destination is its name.
    assert seen["dst"] == host.name
    assert seen["src"] != host.name
    assert seen["src"].startswith(f".{host.name}.")
    assert list(tmp_path.glob(".*.tmp")) == []


# ---------------------------------------------------------------------------
# the sibling lock — taken for the RMW, never the target itself
# ---------------------------------------------------------------------------


def test_register_locks_the_sibling_not_the_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "CLAUDE.md"
    locked: list[int] = []
    real_flock = fcntl.flock

    def spy_flock(fd: int, operation: int) -> None:
        # Record the inode flock is applied to (only on the exclusive acquire).
        # The acquire is non-blocking (LOCK_EX | LOCK_NB), so match the EX bit.
        if operation & fcntl.LOCK_EX:
            locked.append(os.fstat(fd).st_ino)
        real_flock(fd, operation)

    monkeypatch.setattr("punt_vox.core.sibling_lock.fcntl.flock", spy_flock)
    assert _writer(tmp_path).register() is True

    lock = host.parent / ".CLAUDE.md.punt-import.lock"
    # The sibling lock was taken; the target's own inode was never locked (the
    # atomic rename would strand a lock held on it).
    assert lock.stat().st_ino in locked
    assert host.stat().st_ino not in locked


def test_prune_takes_the_sibling_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "CLAUDE.md"
    host.write_text(f"{_REPO}\n", encoding="utf-8")
    locked: list[int] = []
    real_flock = fcntl.flock

    def spy_flock(fd: int, operation: int) -> None:
        # The acquire is non-blocking (LOCK_EX | LOCK_NB), so match the EX bit.
        if operation & fcntl.LOCK_EX:
            locked.append(os.fstat(fd).st_ino)
        real_flock(fd, operation)

    monkeypatch.setattr("punt_vox.core.sibling_lock.fcntl.flock", spy_flock)
    assert _writer(tmp_path).prune() is True
    assert (host.parent / ".CLAUDE.md.punt-import.lock").stat().st_ino in locked
    assert host.stat().st_ino not in locked


# ---------------------------------------------------------------------------
# import-line validation at the construction boundary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_line",
    [
        "",  # empty
        "   ",  # whitespace only
        "\n",  # newline only
        "@a.md\n@b.md",  # embedded newline -> two lines
        "@a.md\n",  # trailing newline
        "@a.md\r\n",  # trailing CRLF
        "a\rb",  # embedded carriage return
        " @a.md",  # leading whitespace
        "@a.md ",  # trailing whitespace
        "\t@a.md",  # leading tab
        "a.md",  # missing @ prefix
        "# not an import",  # missing @ prefix, stray markdown
    ],
)
def test_construction_rejects_malformed_import_line(
    tmp_path: Path, bad_line: str
) -> None:
    with pytest.raises(ValueError):
        ClaudeMdImport(tmp_path / "CLAUDE.md", bad_line)


@pytest.mark.parametrize("good_line", ["@a.md", "@", "@dir/a b.md", "@a\tb.md"])
def test_construction_accepts_a_lone_at_line(tmp_path: Path, good_line: str) -> None:
    assert ClaudeMdImport(tmp_path / "CLAUDE.md", good_line).import_line == good_line


def test_canonical_repo_line_is_accepted(tmp_path: Path) -> None:
    writer = ClaudeMdImport(tmp_path / "CLAUDE.md", _REPO)
    assert writer.import_line == _REPO


def test_occurrences_counts_top_level_copies_only(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    line = "@.punt-labs/vox/CLAUDE.md"
    host.write_text(f"{line}\n```\n{line}\n```\n{line}\n", encoding="utf-8")
    assert ClaudeMdImport(host, line).occurrences() == 2


# ---------------------------------------------------------------------------
# a swapped target is never written through (resolve and write inside the lock)
# ---------------------------------------------------------------------------


def _swap_in_a_link_while_locked(
    monkeypatch: pytest.MonkeyPatch, swapped: Path, target: Path
) -> None:
    """Replace *swapped* with a link to *target* once the lock is held."""
    real_acquire = SiblingLock._acquire

    def acquire_then_swap(self: SiblingLock, lock: int) -> None:
        real_acquire(self, lock)
        swapped.unlink(missing_ok=True)
        swapped.symlink_to(target)

    monkeypatch.setattr(SiblingLock, "_acquire", acquire_then_swap)


@pytest.mark.parametrize("operation", ["register", "prune"])
@pytest.mark.parametrize("through_link", [False, True])
def test_a_target_swapped_for_an_escaping_link_under_the_lock_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, through_link: bool
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    victim = tmp_path / "victim.txt"
    # The file holds the import line only when there is something to prune.
    tail = f"{_REPO}\n" if operation == "prune" else ""
    victim_text = f"# victim\n{tail}"
    victim.write_text(victim_text, encoding="utf-8")
    agents = repo / "AGENTS.md"
    agents.write_text(f"# agents\n{tail}", encoding="utf-8")
    host = repo / "CLAUDE.md"
    if through_link:
        host.symlink_to("AGENTS.md")
    else:
        agents.rename(host)
        agents = host
    writer = ClaudeMdImport(host, _REPO)
    _swap_in_a_link_while_locked(monkeypatch, agents, Path("..") / "victim.txt")

    with pytest.raises(ValueError):
        getattr(writer, operation)()

    assert victim.read_text(encoding="utf-8") == victim_text
    assert agents.is_symlink()
    assert list(repo.glob(".*.tmp")) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="needs O_PATH")
@pytest.mark.parametrize("operation", ["register", "prune"])
def test_a_host_in_a_directory_the_user_cannot_read_is_written(
    tmp_path: Path, operation: str
) -> None:
    directory = tmp_path / "sub"
    directory.mkdir()
    host = directory / "CLAUDE.md"
    host.write_text(f"# rules\n{_REPO}\n" if operation == "prune" else "# rules\n")
    directory.chmod(0o300)
    try:
        assert getattr(ClaudeMdImport(host, _REPO), operation)() is True
    finally:
        directory.chmod(0o700)
    expected = "# rules\n" if operation == "prune" else f"# rules\n{_REPO}\n"
    assert host.read_text(encoding="utf-8") == expected

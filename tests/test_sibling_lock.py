"""Tests for the sibling-file exclusive lock (``SiblingLock``)."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
import threading
from pathlib import Path

import pytest

from punt_vox.core.sibling_lock import SiblingLock


def test_lock_path_is_the_hidden_sibling(tmp_path: Path) -> None:
    host = tmp_path / "CLAUDE.md"
    # The lock is a hidden sibling in the host's own directory, tool-agnostic.
    assert SiblingLock(host).path == tmp_path / ".CLAUDE.md.punt-import.lock"


def test_explicit_lock_path_creates_only_the_local_lock(tmp_path: Path) -> None:
    host = tmp_path / "config" / "vox.md"
    local = tmp_path / "local" / "vox.md.lock"
    lock = SiblingLock(host, lock_path=local)
    with lock.held():
        assert lock.path == local
        assert local.is_file()
        assert not host.parent.exists()


def test_a_read_only_lock_file_can_be_flocked(tmp_path: Path) -> None:
    lock = SiblingLock(tmp_path / "vox.md", mode=0o666)
    previous_umask = os.umask(0o022)
    try:
        with lock.held():
            assert stat.S_IMODE(lock.path.stat().st_mode) == 0o644
    finally:
        os.umask(previous_umask)
    lock.path.chmod(0o444)
    with lock.held():
        assert lock.path.read_text() == ""


def test_held_creates_the_lock_and_flocks_it_exclusively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "CLAUDE.md"
    ops: list[tuple[int, int]] = []
    real_flock = fcntl.flock

    def spy_flock(fd: int, operation: int) -> None:
        assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY
        ops.append((os.fstat(fd).st_ino, operation))
        real_flock(fd, operation)

    monkeypatch.setattr("punt_vox.core.sibling_lock.fcntl.flock", spy_flock)
    lock = SiblingLock(host)
    with lock.held():
        assert lock.path.exists()
        sibling = lock.path.stat().st_ino

    # A non-blocking exclusive acquire then a release, both on the sibling --
    # never the host. The acquire is LOCK_EX | LOCK_NB so contention cannot hang.
    assert ops[0] == (sibling, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert ops[-1] == (sibling, fcntl.LOCK_UN)
    assert all(inode == sibling for inode, _ in ops)


@pytest.mark.parametrize("relative", [False, True])
@pytest.mark.parametrize("readable", [False, True])
def test_permission_denied_falls_back_to_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: bool, readable: bool
) -> None:
    lock = SiblingLock(tmp_path / "vox.md")
    lock.path.touch()
    real_open = os.open
    accesses: list[int] = []

    def shared_open(
        path: str | Path, flags: int, mode: int, *, dir_fd: int | None = None
    ) -> int:
        access = flags & os.O_ACCMODE
        accesses.append(access)
        if access == os.O_WRONLY or not readable:
            raise PermissionError(errno.EACCES, "access denied")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    directory = real_open(tmp_path, os.O_RDONLY) if relative else None
    monkeypatch.setattr("punt_vox.core.sibling_lock.os.open", shared_open)
    try:
        if readable:
            with lock.held(dir_fd=directory):
                assert lock.path.read_text() == ""
        else:
            with pytest.raises(PermissionError), lock.held(dir_fd=directory):
                pytest.fail("an unreadable lock must not enter the critical section")
        assert accesses == [os.O_WRONLY, os.O_RDONLY]
    finally:
        if directory is not None:
            os.close(directory)


def test_held_creates_missing_parent_directory(tmp_path: Path) -> None:
    host = tmp_path / "nested" / "dir" / "CLAUDE.md"
    lock = SiblingLock(host)
    with lock.held():
        assert lock.path.exists()


def test_acquire_times_out_and_names_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A wedged peer must not hang the caller forever: the non-blocking acquire
    # polls a bounded number of times, then raises a clear error naming the host.
    host = tmp_path / "CLAUDE.md"
    lock = SiblingLock(host)

    def always_blocked(_fd: int, _operation: int) -> None:
        raise BlockingIOError

    sleeps: list[float] = []

    def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr("punt_vox.core.sibling_lock.fcntl.flock", always_blocked)
    monkeypatch.setattr("punt_vox.core.sibling_lock.time.sleep", record_sleep)

    with pytest.raises(TimeoutError, match=r"CLAUDE\.md"), lock.held():
        pass

    # One sleep per failed attempt, bounded by the acquire budget.
    assert len(sleeps) == SiblingLock._ACQUIRE_ATTEMPTS


def test_non_contention_oserror_propagates_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A non-contention flock failure -- ENOLCK, an flock-less filesystem, EBADF --
    # is a genuine error, not a wedged peer. It must propagate immediately with its
    # true cause, never be retried and relabelled as a false TimeoutError.
    lock = SiblingLock(tmp_path / "CLAUDE.md")

    def no_locks(_fd: int, _operation: int) -> None:
        raise OSError(errno.ENOLCK, "no locks available")

    sleeps: list[float] = []

    def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr("punt_vox.core.sibling_lock.fcntl.flock", no_locks)
    monkeypatch.setattr("punt_vox.core.sibling_lock.time.sleep", record_sleep)

    with pytest.raises(OSError) as caught, lock.held():
        pass

    # The true errno survives; it is not a TimeoutError, and no retry happened.
    assert caught.value.errno == errno.ENOLCK
    assert not isinstance(caught.value, TimeoutError)
    assert sleeps == []


def test_held_releases_on_exception(tmp_path: Path) -> None:
    # The finally-branch releases even when the with-body raises, so a failed
    # RMW never leaves the lock held.
    lock = SiblingLock(tmp_path / "CLAUDE.md")
    with pytest.raises(ValueError, match="boom"), lock.held():
        raise ValueError("boom")
    # A second acquisition would block forever if the first were never released;
    # that it returns proves the lock was freed.
    with lock.held():
        assert lock.path.exists()


def test_a_symlinked_lock_path_fails_loudly_and_leaves_the_target(
    tmp_path: Path,
) -> None:
    """Root following a user-planted lock symlink must write nothing through it."""
    victim = tmp_path / "victim"
    victim.write_text("precious")
    lock = SiblingLock(tmp_path / "serve.port")
    lock.path.symlink_to(victim)
    with pytest.raises(OSError) as caught, lock.held():
        pass
    assert caught.value.errno == errno.ELOOP
    assert victim.read_text() == "precious"


def test_the_lock_file_is_private_and_never_truncated(tmp_path: Path) -> None:
    lock = SiblingLock(tmp_path / "serve.port")
    with lock.held():
        pass
    assert lock.path.stat().st_mode & 0o777 == 0o600
    lock.path.write_text("left by a peer")
    with lock.held():
        assert lock.path.read_text() == "left by a peer"


def test_held_with_dir_fd_locks_relative_to_the_descriptor(tmp_path: Path) -> None:
    # The lock opens inside the directory the descriptor names, even after that
    # directory is renamed, so a swapped-in path never receives the lock file.
    original = tmp_path / "claude"
    original.mkdir()
    lock = SiblingLock(original / "settings.json")
    dir_fd = os.open(original, os.O_RDONLY | os.O_DIRECTORY)
    try:
        moved = tmp_path / "moved"
        original.rename(moved)
        with lock.held(dir_fd=dir_fd):
            assert (moved / ".settings.json.punt-import.lock").exists()
        assert not original.exists()
    finally:
        os.close(dir_fd)


def test_a_named_pipe_at_the_lock_path_is_refused_and_does_not_hang(
    tmp_path: Path,
) -> None:
    """A FIFO opened for writing would block until a reader came."""
    lock = SiblingLock(tmp_path / "CLAUDE.md")
    os.mkfifo(lock.path)
    outcome: list[BaseException] = []

    def take() -> None:
        try:
            with lock.held():
                pass
        except (OSError, ValueError) as exc:
            outcome.append(exc)

    thread = threading.Thread(target=take, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive(), "taking the lock blocked on the named pipe"
    assert len(outcome) == 1

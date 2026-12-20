"""Tests for punt_vox.core.regular_text_file -- a file never reached through a link."""

from __future__ import annotations

import errno
import os
import socket
import stat
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from punt_vox.core.regular_text_file import RegularTextFile


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "info" / "exclude"


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("theirs\n")
    return elsewhere


class TestRead:
    def test_returns_the_text_without_newline_translation(self, path: Path) -> None:
        path.parent.mkdir()
        path.write_bytes(b"one\r\ntwo\rthree\n")
        assert RegularTextFile(path).read() == "one\r\ntwo\rthree\n"

    def test_a_missing_file_reads_as_empty_and_is_not_created(self, path: Path) -> None:
        assert RegularTextFile(path).read() == ""
        assert not path.exists()
        assert not path.parent.exists()

    def test_a_directory_at_the_path_is_refused_and_leaks_no_descriptor(
        self, path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path.mkdir(parents=True)
        opened: list[int] = []
        real_open = os.open

        def recording(
            target: Path | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
        ) -> int:
            opened.append(real_open(target, flags, mode, dir_fd=dir_fd))
            return opened[-1]

        monkeypatch.setattr("punt_vox.core.regular_text_file.os.open", recording)
        with pytest.raises(ValueError, match="not a regular file") as refusal:
            RegularTextFile(path).read()

        assert str(path) in str(refusal.value)
        assert opened
        for descriptor in opened:
            with pytest.raises(OSError) as closed:
                os.fstat(descriptor)
            assert closed.value.errno == errno.EBADF

    @pytest.mark.parametrize("operation", ["read", "replace"])
    def test_a_named_pipe_at_the_path_is_refused_without_waiting_for_a_writer(
        self, path: Path, operation: str
    ) -> None:
        """Opening a FIFO for reading blocks until someone writes to it."""
        path.parent.mkdir()
        os.mkfifo(path)
        outcome: list[BaseException] = []

        def attempt() -> None:
            file = RegularTextFile(path)
            try:
                if operation == "read":
                    file.read()
                else:
                    file.replace("ours\n")
            except ValueError as exc:
                outcome.append(exc)

        # A daemon thread, so an open that blocks fails this test, not the run.
        worker = threading.Thread(target=attempt, daemon=True)
        worker.start()
        worker.join(5)

        assert not worker.is_alive()
        (refusal,) = outcome
        assert "not a regular file" in str(refusal)
        assert stat.S_ISFIFO(path.lstat().st_mode)

    def test_a_socket_at_the_path_is_refused(self, tmp_path: Path) -> None:
        # A short path: a unix socket address has a small length limit.
        path = Path(tempfile.mkdtemp(dir="/tmp")) / "s"
        listener = socket.socket(socket.AF_UNIX)
        try:
            listener.bind(str(path))
            with pytest.raises(ValueError, match="not a regular file"):
                RegularTextFile(path).read()
            with pytest.raises(ValueError, match="not a regular file"):
                RegularTextFile(path).replace("ours\n")
        finally:
            listener.close()
            path.unlink()
            path.parent.rmdir()

    def test_reads_a_read_only_file_and_leaves_its_mode(self, path: Path) -> None:
        path.parent.mkdir()
        path.write_text("kept\n")
        path.chmod(0o444)
        assert RegularTextFile(path).read() == "kept\n"
        assert path.stat().st_mode & 0o777 == 0o444

    def test_refuses_a_symlink(self, path: Path, outside: Path) -> None:
        path.parent.mkdir()
        path.symlink_to(outside)
        with pytest.raises(ValueError, match="symlink") as refusal:
            RegularTextFile(path).read()
        assert str(path) in str(refusal.value)

    def test_never_creates_a_dangling_links_target(
        self, path: Path, tmp_path: Path
    ) -> None:
        target = tmp_path / "not-yet-there.txt"
        path.parent.mkdir()
        path.symlink_to(target)
        with pytest.raises(ValueError, match="symlink"):
            RegularTextFile(path).read()
        assert not target.exists()

    def test_names_a_file_that_is_not_utf8(self, path: Path) -> None:
        path.parent.mkdir()
        path.write_bytes(b"caf\xe9\n")
        with pytest.raises(UnicodeDecodeError) as failure:
            RegularTextFile(path).read()
        assert str(path) in str(failure.value)
        assert "not valid UTF-8" in str(failure.value)


class TestReplace:
    @pytest.fixture
    def umask(self) -> Iterator[None]:
        before = os.umask(0o077)
        try:
            yield
        finally:
            os.umask(before)

    @pytest.mark.usefixtures("umask")
    def test_a_new_file_gets_the_mode_the_umask_gives(self, path: Path) -> None:
        RegularTextFile(path).replace("new\n")
        assert path.read_text() == "new\n"
        assert path.stat().st_mode & 0o777 == 0o600

    def test_a_failed_first_write_leaves_no_empty_file_behind(
        self, path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def full(_fd: int) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr("punt_vox.core.regular_text_file.os.fsync", full)
        with pytest.raises(OSError, match="No space"):
            RegularTextFile(path).replace("new\n")
        assert not path.exists()
        assert list(path.parent.iterdir()) == []

    def test_replaces_the_text_and_leaves_no_temporary_file(self, path: Path) -> None:
        file = RegularTextFile(path)
        file.replace("new\r\n")
        assert path.read_bytes() == b"new\r\n"
        assert [entry.name for entry in path.parent.iterdir()] == ["exclude"]

    @pytest.mark.parametrize("mode", [0o444, 0o600, 0o664])
    def test_keeps_the_files_mode(self, path: Path, mode: int) -> None:
        path.parent.mkdir()
        path.write_text("old\n")
        path.chmod(mode)
        RegularTextFile(path).replace("new\n")
        assert path.read_text() == "new\n"
        assert path.stat().st_mode & 0o777 == mode

    def test_refuses_a_symlink_and_leaves_its_target(
        self, path: Path, outside: Path
    ) -> None:
        path.parent.mkdir()
        path.symlink_to(outside)
        with pytest.raises(ValueError, match="symlink"):
            RegularTextFile(path).replace("ours\n")
        assert outside.read_text() == "theirs\n"
        assert path.is_symlink()

    def test_a_failed_write_leaves_the_old_text_and_no_temporary_file(
        self, path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path.parent.mkdir()
        path.write_text("old\n")

        def full(_fd: int) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr("punt_vox.core.regular_text_file.os.fsync", full)
        with pytest.raises(OSError, match="No space"):
            RegularTextFile(path).replace("new\n")
        assert path.read_text() == "old\n"
        assert [entry.name for entry in path.parent.iterdir()] == ["exclude"]

    def test_a_failed_first_write_never_removes_another_writers_file(
        self, path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only the file this call created is cleaned up after it."""

        def another_writer_then_fail(
            _file: RegularTextFile, _directory: object, _text: str
        ) -> None:
            # The other writer renames its own file over the path, as an
            # atomic writer does, so the two files exist at once.
            theirs = path.with_name("theirs.tmp")
            theirs.write_text("theirs\n")
            theirs.replace(path)
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(RegularTextFile, "_swap_in", another_writer_then_fail)
        with pytest.raises(OSError, match="No space"):
            RegularTextFile(path).replace("ours\n")
        assert path.read_text() == "theirs\n"

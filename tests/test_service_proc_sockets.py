"""Tests for ProcSockets: listener ownership read straight from a /proc tree."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.deadline import Deadline
from punt_vox.setup.service.listen_address import ListenAddress
from punt_vox.setup.service.proc_sockets import ProcSockets

if TYPE_CHECKING:
    from pathlib import Path

_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when "
_LISTEN_ROW = (
    "   0: 0100007F:20E5 00000000:0000 0A 00000000:00000000 00:00000000 "
    "00000000  1000        0 777 1 0000000000000000 100 0 0 10 0"
)


@pytest.fixture
def proc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A /proc with one IPv4 LISTEN socket on 127.0.0.1:8421, inode 777, held by 123."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "tcp").write_text(f"{_HEADER}\n{_LISTEN_ROW}\n")
    fd_dir = tmp_path / "123" / "fd"
    fd_dir.mkdir(parents=True)
    (fd_dir / "5").symlink_to("socket:[777]")
    return tmp_path


def _sockets() -> ProcSockets:
    return ProcSockets(Deadline.never(), 5.0)


@pytest.mark.usefixtures("proc")
def test_the_holder_of_the_listen_inode_holds_the_port() -> None:
    assert _sockets().holds(123, ListenAddress("127.0.0.1", 8421)) is True


@pytest.mark.usefixtures("proc")
def test_a_listener_on_another_port_is_not_held() -> None:
    assert _sockets().holds(123, ListenAddress("127.0.0.1", 9000)) is False


def test_a_process_without_the_inode_does_not_hold_it(proc: Path) -> None:
    (proc / "124" / "fd").mkdir(parents=True)
    (proc / "124" / "fd" / "5").symlink_to("socket:[778]")

    assert _sockets().holds(124, ListenAddress("127.0.0.1", 8421)) is False


@pytest.mark.usefixtures("proc")
def test_an_unreadable_fd_directory_is_a_failed_probe() -> None:
    with pytest.raises(PortProbeError, match="cannot read"):
        _sockets().holds(999, ListenAddress("127.0.0.1", 8421))


def test_a_malformed_row_is_a_failed_probe(proc: Path) -> None:
    (proc / "net" / "tcp").write_text(f"{_HEADER}\n   0: short row\n")

    with pytest.raises(PortProbeError, match=r"cannot parse .*net/tcp"):
        _sockets().holds(123, ListenAddress("127.0.0.1", 8421))

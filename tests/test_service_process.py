"""Tests for punt_vox.setup.service.process — process management."""
# pyright: reportUnknownLambdaType=false

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from _lifecycle_fakes import FakeClock

from punt_vox.daemon.port_file import PortFile
from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.deadline import Deadline
from punt_vox.setup.service.installer import ServiceInstaller
from punt_vox.setup.service.port_file_cleanup import PortFileCleanup
from punt_vox.setup.service.proc_sockets import ProcSockets
from punt_vox.setup.service.process import DEFAULT_PORT, ProcessManager
from punt_vox.setup.service.stale_port_file import StalePortFile
from punt_vox.setup.service.termination import Termination


@pytest.fixture(autouse=True)
def scratch_run_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point ProcessManager at a scratch run dir, never the user's real one.

    ``kill_stale_daemon`` clears ``serve.port`` itself; with only its process
    calls mocked it would otherwise act on the operator's live run directory.
    """
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))


# ---------------------------------------------------------------------------
# Exec args
# ---------------------------------------------------------------------------


def test_voxd_exec_args() -> None:
    args = ServiceInstaller._voxd_exec_args()
    assert args[0].endswith("voxd")
    assert "--port" in args
    assert str(DEFAULT_PORT) in args


def test_voxd_exec_args_resolves_relative_to_sys_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_voxd_exec_args must use sys.executable/../voxd, not $PATH."""
    bin_dir = tmp_path / "fake-dist" / "bin"
    bin_dir.mkdir(parents=True)
    fake_voxd = bin_dir / "voxd"
    fake_voxd.write_text("#!/bin/sh\necho fake voxd")
    fake_voxd.chmod(0o755)
    fake_python = bin_dir / "python"
    fake_python.write_text('#!/bin/sh\nexec /usr/bin/python3 "$@"')
    fake_python.chmod(0o755)

    monkeypatch.setattr(
        "punt_vox.setup.service.installer.sys.executable", str(fake_python)
    )
    args = ServiceInstaller._voxd_exec_args()
    assert args[0] == str(fake_voxd)
    assert "--port" in args


def test_voxd_exec_args_ignores_stale_voxd_on_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale voxd earlier on $PATH must not be baked into ExecStart."""
    current = tmp_path / "current" / "bin"
    current.mkdir(parents=True)
    (current / "voxd").write_text("current")
    (current / "voxd").chmod(0o755)
    (current / "python").write_text("#!/bin/sh\n")
    (current / "python").chmod(0o755)

    stale_dir = tmp_path / "stale" / "bin"
    stale_dir.mkdir(parents=True)
    (stale_dir / "voxd").write_text("stale")
    (stale_dir / "voxd").chmod(0o755)

    monkeypatch.setenv("PATH", f"{stale_dir}:{current}:/usr/bin:/bin")
    monkeypatch.setattr(
        "punt_vox.setup.service.installer.sys.executable",
        str(current / "python"),
    )

    args = ServiceInstaller._voxd_exec_args()
    assert args[0] == str(current / "voxd"), (
        "Expected sys.executable-relative voxd, "
        f"got {args[0]} — stale binary from PATH leaked in."
    )


# A missing voxd means the install is broken; install.sh is the one repair.
_REINSTALL = "the vox install is incomplete"


def test_voxd_exec_args_missing_binary_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing voxd next to sys.executable must raise SystemExit."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_python = bin_dir / "python"
    fake_python.write_text("#!/bin/sh\n")
    fake_python.chmod(0o755)

    monkeypatch.setattr(
        "punt_vox.setup.service.installer.sys.executable", str(fake_python)
    )
    with pytest.raises(SystemExit, match="voxd binary not found") as raised:
        ServiceInstaller._voxd_exec_args()
    assert _REINSTALL in str(raised.value)


def test_voxd_exec_args_rejects_non_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A voxd file without the executable bit must raise SystemExit."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_python = bin_dir / "python"
    fake_python.write_text("#!/bin/sh\n")
    fake_python.chmod(0o755)
    voxd = bin_dir / "voxd"
    voxd.write_text("#!/bin/sh\n")
    voxd.chmod(0o644)

    monkeypatch.setattr(
        "punt_vox.setup.service.installer.sys.executable", str(fake_python)
    )
    with pytest.raises(SystemExit, match="not executable") as raised:
        ServiceInstaller._voxd_exec_args()
    assert _REINSTALL in str(raised.value)


def test_voxd_exec_args_rejects_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A directory at the voxd path must raise SystemExit, not succeed."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_python = bin_dir / "python"
    fake_python.write_text("#!/bin/sh\n")
    fake_python.chmod(0o755)
    (bin_dir / "voxd").mkdir()

    monkeypatch.setattr(
        "punt_vox.setup.service.installer.sys.executable", str(fake_python)
    )
    with pytest.raises(SystemExit, match="voxd binary not found") as raised:
        ServiceInstaller._voxd_exec_args()
    assert _REINSTALL in str(raised.value)


# ---------------------------------------------------------------------------
# find_pid_on_port -- fails closed
# ---------------------------------------------------------------------------


def _ran(returncode: int, stdout: str = "", stderr: str = "") -> MagicMock:
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_macos(mock_run: MagicMock, _mock_sys: MagicMock) -> None:
    mgr = ProcessManager()
    mock_run.return_value = _ran(0, "12345\n")
    assert mgr.find_pid_on_port(8421) == [12345]
    assert mock_run.call_args.kwargs["timeout"] == 5


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_macos_multiple(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mgr = ProcessManager()
    mock_run.return_value = _ran(0, "12345\n67890\n")
    assert mgr.find_pid_on_port(8421) == [12345, 67890]


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_ignores_non_decimal_digits(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """Superscript digits pass str.isdigit but break int(); isdecimal drops them."""
    mock_run.return_value = _ran(0, "123\n²\n456\n")
    assert ProcessManager().find_pid_on_port(8421) == [123, 456]


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_linux(mock_run: MagicMock, _mock_sys: MagicMock) -> None:
    mgr = ProcessManager()
    mock_run.return_value = _ran(0, "8421/tcp:  6789\n")
    assert mgr.find_pid_on_port(8421) == [6789]
    assert mock_run.call_args.args[0] == ["fuser", "8421/tcp"]


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_exit_1_empty_is_empty(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """The tool ran cleanly and found nothing: the port is genuinely empty."""
    mock_run.return_value = _ran(1)
    assert ProcessManager().find_pid_on_port(8421) == []


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_error_exit_raises(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """An error exit is a broken probe, never an empty port."""
    mock_run.return_value = _ran(2, stderr="fuser: bad option")
    with pytest.raises(PortProbeError, match="fuser exited 2"):
        ProcessManager().find_pid_on_port(8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch(
    "punt_vox.setup.service.process.subprocess.run",
    side_effect=subprocess.TimeoutExpired(cmd="lsof", timeout=5),
)
def test_find_pid_on_port_timeout_raises(
    _mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """A stalled tool raises -- it cannot read as an empty port."""
    with pytest.raises(PortProbeError, match="lsof"):
        ProcessManager().find_pid_on_port(8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch(
    "punt_vox.setup.service.process.subprocess.run",
    side_effect=FileNotFoundError(2, "No such file or directory"),
)
def test_find_pid_on_port_fuser_missing_raises_naming_psmisc(
    _mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """A missing fuser raises naming the tool and the package that ships it."""
    with pytest.raises(PortProbeError, match=r"fuser: not found \(install psmisc\)"):
        ProcessManager().find_pid_on_port(8421)


# ---------------------------------------------------------------------------
# holds_port -- one process, never a walk of every open file; fails closed
# ---------------------------------------------------------------------------


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_macos_asks_lsof_about_one_pid(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mock_run.return_value = _ran(0, "p123\nf5\ntIPv4\nn127.0.0.1:8421\n")
    assert ProcessManager().holds_port(123, "127.0.0.1", 8421) is True
    argv = mock_run.call_args.args[0]
    assert argv[:1] == ["lsof"]
    assert argv[argv.index("-p") + 1] == "123"
    assert "-a" in argv
    assert "-Fnt" in argv
    assert "-iTCP:8421" in argv
    assert "-sTCP:LISTEN" in argv


@pytest.mark.parametrize(
    ("family", "name", "host", "held"),
    [
        pytest.param("IPv4", "127.0.0.1:8421", "127.0.0.1", True, id="exact-v4"),
        pytest.param("IPv4", "127.0.0.1:8421", "::1", False, id="v4-listener-v6-host"),
        pytest.param("IPv6", "[::1]:8421", "::1", True, id="exact-v6"),
        pytest.param(
            "IPv6", "[::1]:8421", "127.0.0.1", False, id="v6-listener-v4-host"
        ),
        pytest.param("IPv4", "*:8421", "127.0.0.1", True, id="v4-wildcard-serves-v4"),
        pytest.param("IPv6", "*:8421", "::1", True, id="v6-wildcard-serves-v6"),
        pytest.param("IPv6", "*:8421", "127.0.0.1", False, id="v6-wildcard-not-v4"),
        pytest.param("IPv4", "*:8421", "::1", False, id="v4-wildcard-not-v6"),
        pytest.param(
            "IPv6", "[::ffff:127.0.0.1]:8421", "127.0.0.1", True, id="v4-mapped"
        ),
        pytest.param("IPv4", "127.0.0.2:8421", "127.0.0.1", False, id="other-loopback"),
    ],
)
@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_macos_matches_the_listeners_address(
    mock_run: MagicMock,
    _mock_sys: MagicMock,
    family: str,
    name: str,
    host: str,
    held: bool,
) -> None:
    """A listener on the port at another address, or a wildcard of the other
    family (uvicorn sets IPV6_V6ONLY, so [::] does not serve 127.0.0.1), is
    not the one the token reaches."""
    mock_run.return_value = _ran(0, f"p123\nf5\nt{family}\nn{name}\n")
    assert ProcessManager().holds_port(123, host, 8421) is held
    assert "-Fnt" in mock_run.call_args.args[0]


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_macos_silent_exit_1_is_not_held(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mock_run.return_value = _ran(1)
    assert ProcessManager().holds_port(123, "127.0.0.1", 8421) is False


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_macos_lsof_failure_raises(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mock_run.return_value = _ran(1, stderr="lsof: no process ID found: 123")
    with pytest.raises(PortProbeError, match="cannot inspect pid 123 on port 8421"):
        ProcessManager().holds_port(123, "127.0.0.1", 8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_is_cut_to_the_deadline(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mock_run.return_value = _ran(0, "p123\ntIPv4\nn127.0.0.1:8421\n")
    clock = FakeClock()
    ProcessManager().within(Deadline(clock.monotonic, 0.75)).holds_port(
        123, "127.0.0.1", 8421
    )
    assert mock_run.call_args.kwargs["timeout"] == pytest.approx(0.75)


def _row(local: str, inode: str) -> str:
    """Return one LISTEN row of /proc/net/tcp or tcp6 at *local* (HEXIP:HEXPORT)."""
    return (
        f"   0: {local} 00000000:0000 0A 00000000:00000000 00:00000000 "
        f"00000000  1000        0 {inode} 1 0000000000000000 100 0 0 10 0"
    )


_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when "


def _proc_tree(
    root: Path,
    pid: int,
    inode: str,
    *,
    port_hex: str = "20E5",
    local: str = "0100007F",
    table: str = "tcp",
) -> None:
    """Lay out /proc/net/<table> with one LISTEN row at *local* and *pid*'s fds."""
    (root / "net").mkdir()
    (root / "net" / table).write_text(
        f"{_HEADER}\n{_row(f'{local}:{port_hex}', inode)}\n"
    )
    fd_dir = root / str(pid) / "fd"
    fd_dir.mkdir(parents=True)
    (fd_dir / "0").symlink_to("/dev/null")
    (fd_dir / "5").symlink_to(f"socket:[{inode}]")


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_matches_the_listen_inode(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    assert ProcessManager().holds_port(123, "127.0.0.1", 8421) is True
    assert ProcessManager().holds_port(123, "127.0.0.1", 9000) is False


@pytest.mark.parametrize(
    ("row", "why"),
    [
        pytest.param("   0: 0100007F:20E5 00000000:0000 0A", "short", id="short-row"),
        pytest.param(
            "   0: 0100007F:ZZZZ 00000000:0000 0A 00000000:00000000 00:00000000 "
            "00000000  1000        0 777 1 0000000000000000 100 0 0 10 0",
            "non-hex",
            id="non-hex-port",
        ),
        pytest.param(
            "   0: 0100007F 00000000:0000 0A 00000000:00000000 00:00000000 "
            "00000000  1000        0 777 1 0000000000000000 100 0 0 10 0",
            "no colon",
            id="address-without-port",
        ),
    ],
)
@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_malformed_table_row_raises(
    _mock_sys: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    row: str,
    why: str,
) -> None:
    """A row the parser cannot read is a failed probe, never a traceback."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    (tmp_path / "net" / "tcp").write_text(f"header\n{row}\n")
    with pytest.raises(PortProbeError, match=r"cannot parse .*net/tcp") as caught:
        ProcessManager().holds_port(123, "127.0.0.1", 8421)
    assert row.strip()[:24] in str(caught.value)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_non_ascii_table_raises(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    (tmp_path / "net" / "tcp").write_bytes(b"header\n\xff\xfe\n")
    with pytest.raises(PortProbeError, match=r"cannot read .*net/tcp"):
        ProcessManager().holds_port(123, "127.0.0.1", 8421)


@pytest.mark.parametrize(
    ("table", "local", "host", "held"),
    [
        pytest.param("tcp", "0100007F", "127.0.0.1", True, id="exact-v4"),
        pytest.param("tcp", "0100007F", "::1", False, id="v4-listener-v6-host"),
        pytest.param("tcp", "00000000", "127.0.0.1", True, id="wildcard-v4"),
        pytest.param("tcp", "0200007F", "127.0.0.1", False, id="other-loopback"),
        pytest.param(
            "tcp6", "00000000000000000000000001000000", "::1", True, id="exact-v6"
        ),
        pytest.param(
            "tcp6",
            "00000000000000000000000001000000",
            "127.0.0.1",
            False,
            id="v6-listener-v4-host",
        ),
        pytest.param(
            "tcp6",
            "0000000000000000FFFF00000100007F",
            "127.0.0.1",
            True,
            id="v4-mapped",
        ),
        pytest.param(
            "tcp6", "00000000000000000000000000000000", "::1", True, id="wildcard-v6"
        ),
        pytest.param(
            "tcp6",
            "00000000000000000000000000000000",
            "127.0.0.1",
            False,
            id="v6-wildcard-does-not-serve-v4",
        ),
        pytest.param("tcp", "00000000", "::1", False, id="v4-wildcard-not-v6"),
    ],
)
@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_matches_the_listeners_address(
    _mock_sys: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    table: str,
    local: str,
    host: str,
    held: bool,
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777", local=local, table=table)
    assert ProcessManager().holds_port(123, host, 8421) is held


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_an_fd_closed_mid_scan_is_skipped(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An fd the process closes between the listing and the readlink is not a
    failed probe: the remaining fds still decide."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    (tmp_path / "123" / "fd" / "3").symlink_to("/dev/null")
    real_readlink = Path.readlink

    def closed_mid_scan(self: Path) -> Path:
        if self.name == "3":
            raise FileNotFoundError(2, "No such file or directory", str(self))
        return real_readlink(self)

    monkeypatch.setattr(Path, "readlink", closed_mid_scan)
    assert ProcessManager().holds_port(123, "127.0.0.1", 8421) is True


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_scoped_ipv6_target_is_held(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``::1%1`` from the installed bind: no OSError, the tcp6 row is matched."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(
        tmp_path, 123, "777", local="00000000000000000000000001000000", table="tcp6"
    )
    assert ProcessManager().holds_port(123, "::1%1", 8421) is True


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_holds_port_macos_scoped_ipv6_target_is_held(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    mock_run.return_value = _ran(0, "p123\nf5\ntIPv6\nn[::1]:8421\n")
    assert ProcessManager().holds_port(123, "::1%1", 8421) is True


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_holds_port_with_an_unformable_host_is_a_failed_probe(
    system: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gates catch PortProbeError only: a host that is not an IP literal
    must close the door as a failed probe, never escape as a bare error."""
    monkeypatch.setattr(
        "punt_vox.setup.service.process.platform.system", lambda: system
    )
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    with pytest.raises(PortProbeError, match="cannot form the listener address"):
        ProcessManager().holds_port(123, "localhost", 8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_another_process_socket_is_not_held(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    (tmp_path / "124" / "fd").mkdir(parents=True)
    (tmp_path / "124" / "fd" / "5").symlink_to("socket:[778]")
    assert ProcessManager().holds_port(124, "127.0.0.1", 8421) is False


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_unreadable_fd_dir_raises(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another user's /proc/<pid>/fd is unreadable: never read as "not held"."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    with pytest.raises(PortProbeError, match="cannot read"):
        ProcessManager().holds_port(999, "127.0.0.1", 8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_after_the_deadline_never_reads(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    clock = FakeClock()
    bounded = ProcessManager().within(Deadline(clock.monotonic, 1.0))
    clock.advance(1.5)
    with pytest.raises(PortProbeError, match="cannot inspect pid 123 on port 8421"):
        bounded.holds_port(123, "127.0.0.1", 8421)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_stops_between_fds_when_the_deadline_passes(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process with many fds: the scan checks the deadline per fd, not once."""
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    for fd in range(6, 12):
        (tmp_path / "123" / "fd" / str(fd)).symlink_to("/dev/null")
    clock = FakeClock()
    real_link = ProcSockets._link  # pyright: ignore[reportPrivateUsage]

    def slow_link(entry: Path) -> str:
        clock.advance(0.4)  # each readlink costs 0.4 s on a loaded box
        return real_link(entry)

    monkeypatch.setattr(ProcSockets, "_link", staticmethod(slow_link))
    bounded = ProcessManager().within(Deadline(clock.monotonic, 1.0))
    with pytest.raises(PortProbeError, match="holder check ran out of time"):
        bounded.holds_port(123, "127.0.0.1", 8421)
    assert clock.monotonic() < 2.0  # stopped early, not after all eight fds


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
def test_holds_port_linux_stops_between_tables_when_the_deadline_passes(
    _mock_sys: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcSockets, "_PROC", tmp_path)
    _proc_tree(tmp_path, 123, "777")
    (tmp_path / "net" / "tcp6").write_text(f"{_HEADER}\n")
    clock = FakeClock()
    real_read_text = Path.read_text

    def slow_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self.parent.name == "net":
            clock.advance(0.7)  # each table read costs 0.7 s
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", slow_read_text)
    bounded = ProcessManager().within(Deadline(clock.monotonic, 1.0))
    with pytest.raises(PortProbeError, match="holder check ran out of time"):
        bounded.holds_port(123, "127.0.0.1", 8421)


# ---------------------------------------------------------------------------
# owner_uid -- the process's real uid, from ps; fails closed
# ---------------------------------------------------------------------------


@patch("punt_vox.setup.service.process.subprocess.run")
def test_owner_uid_reads_the_real_uid(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(0, "  1001\n")
    assert ProcessManager().owner_uid(123) == 1001
    argv = mock_run.call_args.args[0]
    assert argv[:4] == ["ps", "-ww", "-p", "123"]
    assert "uid=" in argv


@patch("punt_vox.setup.service.process.subprocess.run")
def test_owner_uid_gone_pid_is_none(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(1)
    assert ProcessManager().owner_uid(123) is None


@patch("punt_vox.setup.service.process.subprocess.run")
def test_owner_uid_ps_failure_raises(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(2, stderr="ps: illegal option")
    with pytest.raises(PortProbeError, match="ps exited 2"):
        ProcessManager().owner_uid(123)


@patch("punt_vox.setup.service.process.subprocess.run")
def test_owner_uid_unparseable_raises(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(0, "not a uid\n")
    with pytest.raises(PortProbeError, match="cannot inspect pid 123"):
        ProcessManager().owner_uid(123)


# ---------------------------------------------------------------------------
# identity / is_vox_daemon_process -- fails closed
# ---------------------------------------------------------------------------

_LSTART = "Tue Nov  4 15:53:01 2026"


@patch("punt_vox.setup.service.process.subprocess.run")
def test_identity_parses_start_time_and_command(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(0, f"{_LSTART} /opt/bin/voxd --port 8421\n")
    seen = ProcessManager().identity(123)
    assert seen is not None
    assert seen.started == _LSTART
    assert seen.command == "/opt/bin/voxd --port 8421"
    argv = mock_run.call_args.args[0]
    assert argv == ["ps", "-ww", "-p", "123", "-o", "lstart=", "-o", "command="]


@patch("punt_vox.setup.service.process.subprocess.run")
def test_identity_gone_pid_is_none(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(1)
    assert ProcessManager().identity(123) is None


@patch("punt_vox.setup.service.process.subprocess.run")
def test_identity_ps_failure_raises(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(2, stderr="ps: illegal option")
    with pytest.raises(PortProbeError, match="ps exited 2"):
        ProcessManager().identity(123)


@patch("punt_vox.setup.service.process.subprocess.run")
def test_is_vox_daemon_process_true(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(0, f"{_LSTART} /usr/local/bin/voxd --port 8421")
    assert ProcessManager().is_vox_daemon_process(123) is True


@patch("punt_vox.setup.service.process.subprocess.run")
def test_is_vox_daemon_process_python_launched_voxd(mock_run: MagicMock) -> None:
    """A voxd run through its interpreter still names voxd on the command line."""
    cmd = "/home/u/.local/share/uv/tools/punt-vox/bin/python /home/u/.local/bin/voxd"
    mock_run.return_value = _ran(0, f"{_LSTART} {cmd}")
    assert ProcessManager().is_vox_daemon_process(123) is True


@patch("punt_vox.setup.service.process.subprocess.run")
def test_is_vox_daemon_process_retired_serve_form_is_not_voxd(
    mock_run: MagicMock,
) -> None:
    """The retired ``vox serve`` command line no longer counts as the daemon."""
    mock_run.return_value = _ran(0, f"{_LSTART} /Users/someone/.local/bin/vox serve")
    assert ProcessManager().is_vox_daemon_process(123) is False


@patch("punt_vox.setup.service.process.subprocess.run")
def test_is_vox_daemon_process_false(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(0, f"{_LSTART} nginx: master process")
    assert ProcessManager().is_vox_daemon_process(123) is False


@patch(
    "punt_vox.setup.service.process.subprocess.run",
    side_effect=subprocess.TimeoutExpired(cmd="ps", timeout=5),
)
def test_is_vox_daemon_process_timeout_raises(_mock_run: MagicMock) -> None:
    """A ps timeout raises rather than reading as "not voxd"."""
    with pytest.raises(PortProbeError, match="ps"):
        ProcessManager().is_vox_daemon_process(123)


@patch("punt_vox.setup.service.process.subprocess.run")
def test_is_vox_daemon_process_ps_failure_raises(mock_run: MagicMock) -> None:
    mock_run.return_value = _ran(2)
    with pytest.raises(PortProbeError):
        ProcessManager().is_vox_daemon_process(123)


# ---------------------------------------------------------------------------
# kill_pid -- through a pinned handle
# ---------------------------------------------------------------------------


def test_kill_pid_terminates_through_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    handle = MagicMock()
    handle.terminate.return_value = Termination.EXITED
    monkeypatch.setattr(ProcessManager, "open_voxd", lambda self, pid: handle)
    assert ProcessManager().kill_pid(100) is True
    handle.terminate.assert_called_once_with(7.0)


def test_kill_pid_gone_or_not_voxd_signals_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ProcessManager, "open_voxd", lambda self, pid: None)
    assert ProcessManager().kill_pid(100) is True


def test_kill_pid_survivor_reports_false(monkeypatch: pytest.MonkeyPatch) -> None:
    handle = MagicMock()
    handle.terminate.return_value = Termination.SURVIVED
    monkeypatch.setattr(ProcessManager, "open_voxd", lambda self, pid: handle)
    assert ProcessManager().kill_pid(100) is False


# ---------------------------------------------------------------------------
# kill_stale_daemon
# ---------------------------------------------------------------------------


@patch.object(ProcessManager, "kill_pid", return_value=True)
@patch.object(ProcessManager, "is_vox_daemon_process", return_value=True)
@patch.object(ProcessManager, "find_pid_on_port", return_value=[999])
@patch.object(ProcessManager, "read_port_file", return_value=8421)
def test_kill_stale_daemon_kills_process_and_clears_its_file(
    _mock_port: MagicMock,
    mock_find: MagicMock,
    _mock_is_vox: MagicMock,
    mock_kill: MagicMock,
    tmp_path: Path,
) -> None:
    (tmp_path / "serve.port").write_text("8421")
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is True
    mock_find.assert_called_once_with(8421)
    mock_kill.assert_called_once_with(999)
    assert not (tmp_path / "serve.port").exists()


def test_kill_stale_daemon_keeps_a_file_published_during_the_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A voxd the manager respawns while the old one dies keeps its file."""
    (tmp_path / "serve.port").write_text("8421")

    def kill_and_respawn(self: ProcessManager, pid: int) -> bool:
        PortFile(tmp_path).write(8421)
        return True

    monkeypatch.setattr(ProcessManager, "read_port_file", lambda self: 8421)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", lambda self, port: [999])
    monkeypatch.setattr(ProcessManager, "is_vox_daemon_process", lambda self, p: True)
    monkeypatch.setattr(ProcessManager, "kill_pid", kill_and_respawn)
    assert ProcessManager().kill_stale_daemon() is True
    assert (tmp_path / "serve.port").read_text() == "8421"


@patch.object(ProcessManager, "find_pid_on_port", return_value=[])
@patch.object(ProcessManager, "read_port_file", return_value=None)
def test_kill_stale_daemon_no_process(
    _mock_port: MagicMock, _mock_find: MagicMock
) -> None:
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is False


@patch.object(ProcessManager, "kill_pid", return_value=True)
@patch.object(ProcessManager, "is_vox_daemon_process", return_value=True)
@patch.object(ProcessManager, "find_pid_on_port", return_value=[555])
@patch.object(ProcessManager, "read_port_file", return_value=None)
def test_kill_stale_daemon_uses_default_port(
    _mock_port: MagicMock,
    mock_find: MagicMock,
    _mock_is_vox: MagicMock,
    mock_kill: MagicMock,
) -> None:
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is True
    mock_find.assert_called_once_with(DEFAULT_PORT)


@patch.object(ProcessManager, "kill_pid")
@patch.object(ProcessManager, "is_vox_daemon_process", return_value=False)
@patch.object(ProcessManager, "find_pid_on_port", return_value=[999])
@patch.object(ProcessManager, "read_port_file", return_value=8421)
def test_kill_stale_daemon_skips_non_vox_process(
    _mock_port: MagicMock,
    _mock_find: MagicMock,
    _mock_is_vox: MagicMock,
    mock_kill: MagicMock,
) -> None:
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is False
    mock_kill.assert_not_called()


@patch.object(ProcessManager, "kill_pid", return_value=True)
@patch.object(ProcessManager, "is_vox_daemon_process", side_effect=[False, True])
@patch.object(ProcessManager, "find_pid_on_port", return_value=[100, 200])
@patch.object(ProcessManager, "read_port_file", return_value=8421)
def test_kill_stale_daemon_iterates_pids(
    _mock_port: MagicMock,
    _mock_find: MagicMock,
    mock_is_vox: MagicMock,
    mock_kill: MagicMock,
    tmp_path: Path,
) -> None:
    """First PID is a client (not vox), second is the daemon -- kills second."""
    (tmp_path / "serve.port").write_text("8421")
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is True
    assert mock_is_vox.call_count == 2
    mock_kill.assert_called_once_with(200)
    assert not (tmp_path / "serve.port").exists()


@patch.object(ProcessManager, "kill_pid", return_value=False)
@patch.object(ProcessManager, "is_vox_daemon_process", return_value=True)
@patch.object(ProcessManager, "find_pid_on_port", return_value=[999])
@patch.object(ProcessManager, "read_port_file", return_value=8421)
def test_kill_stale_daemon_no_cleanup_on_kill_failure(
    _mock_port: MagicMock,
    _mock_find: MagicMock,
    _mock_is_vox: MagicMock,
    mock_kill: MagicMock,
    tmp_path: Path,
) -> None:
    """When kill_pid fails, state files are NOT removed."""
    (tmp_path / "serve.port").write_text("8421")
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is False
    mock_kill.assert_called_once_with(999)
    assert (tmp_path / "serve.port").read_text() == "8421"


# ---------------------------------------------------------------------------
# ensure_port_free
# ---------------------------------------------------------------------------


@patch.object(ProcessManager, "find_pid_on_port", return_value=[1234])
@patch.object(ProcessManager, "kill_stale_daemon", return_value=False)
def test_ensure_port_free_raises_when_occupied(
    _mock_kill: MagicMock,
    _mock_find: MagicMock,
) -> None:
    """ensure_port_free raises SystemExit when port is still occupied after kill."""
    with pytest.raises(SystemExit, match="still in use"):
        ProcessManager().ensure_port_free()


@patch.object(ProcessManager, "find_pid_on_port", return_value=[])
@patch.object(ProcessManager, "kill_stale_daemon", return_value=False)
def test_ensure_port_free_succeeds_when_clear(
    _mock_kill: MagicMock,
    _mock_find: MagicMock,
) -> None:
    """ensure_port_free succeeds when no PIDs on port after kill."""
    ProcessManager().ensure_port_free()  # Should not raise


def test_ensure_port_free_uses_port_file_not_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-kill port re-check targets the port file, not ``DEFAULT_PORT``."""
    captured: list[int] = []

    def fake_find(self: ProcessManager, port: int) -> list[int]:
        captured.append(port)
        return []

    monkeypatch.setattr(ProcessManager, "read_port_file", lambda self: 9999)
    monkeypatch.setattr(ProcessManager, "kill_stale_daemon", lambda self: True)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", fake_find)

    ProcessManager().ensure_port_free()

    assert captured == [9999], (
        f"ensure_port_free checked the wrong port: expected [9999], got {captured}"
    )


def test_ensure_port_free_error_message_reports_actual_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SystemExit message must name the ACTUAL port, not DEFAULT_PORT."""
    monkeypatch.setattr(ProcessManager, "read_port_file", lambda self: 9999)
    monkeypatch.setattr(ProcessManager, "kill_stale_daemon", lambda self: False)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", lambda self, port: [5555])

    with pytest.raises(SystemExit, match="Port 9999 is still in use"):
        ProcessManager().ensure_port_free()


def test_ensure_port_free_falls_back_to_default_when_port_file_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No port file on disk: fall back to ``DEFAULT_PORT`` for the re-check."""
    captured: list[int] = []

    def fake_find(self: ProcessManager, port: int) -> list[int]:
        captured.append(port)
        return []

    monkeypatch.setattr(ProcessManager, "read_port_file", lambda self: None)
    monkeypatch.setattr(ProcessManager, "kill_stale_daemon", lambda self: False)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", fake_find)

    ProcessManager().ensure_port_free()

    assert captured == [DEFAULT_PORT]


def test_ensure_port_free_reads_port_file_before_kill_stale_daemon(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Port file read MUST happen BEFORE ``kill_stale_daemon`` runs.

    A successful kill removes the port file, so reading it afterwards would
    re-check the default port instead of the one voxd last bound.
    """
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    port_file = tmp_path / "serve.port"
    port_file.write_text("9999\n", encoding="utf-8")

    kill_called: list[bool] = []

    def spy_kill(self: ProcessManager) -> bool:
        kill_called.append(True)
        # Simulate the real kill_stale_daemon happy-path: port file removed.
        port_file.unlink()
        return True

    captured_port: list[int] = []

    def spy_find(self: ProcessManager, port: int) -> list[int]:
        captured_port.append(port)
        return []

    monkeypatch.setattr(ProcessManager, "kill_stale_daemon", spy_kill)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", spy_find)

    ProcessManager().ensure_port_free()

    assert kill_called == [True]
    assert captured_port == [9999], (
        f"find_pid_on_port was called with {captured_port}, not [9999]."
    )
    assert DEFAULT_PORT not in captured_port


# ---------------------------------------------------------------------------
# Fail closed on stderr, listeners only, port file errors surface
# ---------------------------------------------------------------------------


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_exit_1_with_stderr_raises(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """Exit 1 is "found nothing" only when the tool also said nothing."""
    mock_run.return_value = _ran(1, stderr="fuser: permission denied")
    with pytest.raises(PortProbeError, match="permission denied"):
        ProcessManager().find_pid_on_port(8421)


@patch("punt_vox.setup.service.process.subprocess.run")
def test_identity_exit_1_with_stderr_raises(mock_run: MagicMock) -> None:
    """A ps error exiting 1 must not read as "gone"."""
    mock_run.return_value = _ran(1, stderr="ps: fatal error")
    with pytest.raises(PortProbeError, match="fatal error"):
        ProcessManager().identity(123)


@patch("punt_vox.setup.service.process.subprocess.run")
def test_identity_unparseable_ps_line_is_port_probe_error(mock_run: MagicMock) -> None:
    """A malformed ps line fails the probe, never escapes as ValueError."""
    mock_run.return_value = _ran(0, "garbage")
    with pytest.raises(PortProbeError, match="unparseable"):
        ProcessManager().identity(123)


@patch("punt_vox.setup.service.process.platform.system", return_value="Darwin")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_find_pid_on_port_macos_lists_listeners_only(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    """lsof matches only the TCP listener, not clients whose peer is 8421."""
    mock_run.return_value = _ran(0, "12345\n")
    ProcessManager().find_pid_on_port(8421)
    assert mock_run.call_args.args[0] == [
        "lsof",
        "-w",
        "-nP",
        "-t",
        "-iTCP:8421",
        "-sTCP:LISTEN",
    ]


def test_read_port_file_missing_is_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    assert ProcessManager().read_port_file() is None


def test_read_port_file_accepts_a_valid_off_port_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").write_text(" 9000\n")
    assert ProcessManager().read_port_file() == 9000


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not-a-port",
        "0",
        "65536",
        "+8422",
        "8_422",
        pytest.param("9" * 4301, id="oversized-decimal"),
    ],
)
def test_read_port_file_unparseable_is_a_stale_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    """An invalid serve.port warns and reads as absent."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    port_file = tmp_path / "serve.port"
    port_file.write_text(content)
    with caplog.at_level("WARNING", logger="punt_vox.setup.service.stale_port_file"):
        port = ProcessManager().read_port_file()
    assert port is None
    preview = repr(content[:32]) + ("..." if len(content) > 32 else "")
    assert caplog.messages == [
        f"Ignoring stale {port_file}: {preview} is not a port (1-65535)"
    ]


def test_read_port_file_read_error_is_surfaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read error other than not-found still fails loudly."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").mkdir()
    with pytest.raises(PortProbeError, match=r"serve\.port"):
        ProcessManager().read_port_file()


def test_read_port_file_invalid_utf8_is_a_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A serve.port that is not UTF-8 is unreadable evidence, not absence."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").write_bytes(b"\xff")
    with pytest.raises(PortProbeError) as raised:
        ProcessManager().read_port_file()
    assert str(raised.value) == f"cannot read {tmp_path / 'serve.port'}: invalid UTF-8"
    assert raised.value.__cause__ is None


@pytest.mark.parametrize(
    ("content", "kept", "outcome"),
    [
        ("8421", False, PortFileCleanup.REMOVED),
        ("", False, PortFileCleanup.REMOVED),
        ("84x", False, PortFileCleanup.REMOVED),
        ("9000", True, PortFileCleanup.OTHER_PORT),
    ],
)
def test_discard_port_file_removes_the_port_or_a_stale_leftover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    content: str,
    kept: bool,
    outcome: PortFileCleanup,
) -> None:
    """A file naming the port, or one that does not parse, is removed."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").write_text(content)
    assert ProcessManager().discard_port_file(8421) is outcome
    assert (tmp_path / "serve.port").exists() is kept


def test_discard_port_file_without_a_file_is_a_no_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    assert ProcessManager().discard_port_file(8421) is PortFileCleanup.ABSENT
    assert not (tmp_path / "serve.port").exists()


def test_discard_port_file_unlink_failure_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A removal that fails is reported to the caller, not only logged."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").write_text("8421")

    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(PortProbeError, match="read-only"):
        ProcessManager().discard_port_file(8421)


def test_discard_port_file_read_failure_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").mkdir()
    with pytest.raises(PortProbeError, match=r"serve\.port"):
        ProcessManager().discard_port_file(8421)


# ---------------------------------------------------------------------------
# A bounded manager: every probe command shares one deadline
# ---------------------------------------------------------------------------


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_probe_timeout_is_cut_to_what_the_deadline_leaves(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    clock = [0.0]
    mgr = ProcessManager().within(Deadline(lambda: clock[0], 5.0))
    clock[0] = 3.5
    mock_run.return_value = _ran(1)
    assert mgr.find_pid_on_port(8421) == []
    assert mock_run.call_args.kwargs["timeout"] == pytest.approx(1.5)


@patch("punt_vox.setup.service.process.platform.system", return_value="Linux")
@patch("punt_vox.setup.service.process.subprocess.run")
def test_probe_after_the_deadline_never_runs(
    mock_run: MagicMock, _mock_sys: MagicMock
) -> None:
    clock = [0.0]
    mgr = ProcessManager().within(Deadline(lambda: clock[0], 5.0))
    clock[0] = 5.0
    with pytest.raises(PortProbeError, match="deadline"):
        mgr.identity(123)
    mock_run.assert_not_called()


def test_discard_paused_after_its_check_never_deletes_a_publishing_voxds_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI cleanup and voxd's publish share one lock: no publish lands
    between the cleanup's read of serve.port and its unlink."""
    monkeypatch.setattr(ProcessManager, "_run_dir", staticmethod(lambda: tmp_path))
    (tmp_path / "serve.port").write_text("8421")
    checked, resume = threading.Event(), threading.Event()
    real_unlink = Path.unlink

    def unlink_after_a_pause(self: Path, missing_ok: bool = False) -> None:
        if self.name == "serve.port" and not checked.is_set():
            checked.set()
            resume.wait(timeout=5.0)
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_after_a_pause)
    outcome: list[PortFileCleanup] = []
    cleaner = threading.Thread(
        target=lambda: outcome.append(ProcessManager().discard_port_file(8421))
    )
    cleaner.start()
    assert checked.wait(timeout=5.0)
    publisher = threading.Thread(target=PortFile(tmp_path).write, args=(8421,))
    publisher.start()
    publisher.join(timeout=0.5)
    resume.set()
    cleaner.join(timeout=10.0)
    publisher.join(timeout=10.0)
    assert not cleaner.is_alive()
    assert not publisher.is_alive()
    assert outcome == [PortFileCleanup.REMOVED]
    assert (tmp_path / "serve.port").read_text() == "8421"


# ---------------------------------------------------------------------------
# A cleanup failure after a successful kill never undoes the kill
# ---------------------------------------------------------------------------


def _one_voxd_on_8421(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Script one voxd on 8421 that the kill stops; return the killed pids."""
    killed: list[int] = []

    def kill(self: ProcessManager, pid: int) -> bool:
        killed.append(pid)
        return True

    monkeypatch.setattr(ProcessManager, "read_port_file", lambda self: 8421)
    monkeypatch.setattr(ProcessManager, "find_pid_on_port", lambda self, port: [999])
    monkeypatch.setattr(ProcessManager, "is_vox_daemon_process", lambda self, p: True)
    monkeypatch.setattr(ProcessManager, "kill_pid", kill)
    return killed


def test_kill_stale_daemon_survives_a_cleanup_failure_after_the_kill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The daemon is gone; a serve.port that cannot be cleared is a note."""
    (tmp_path / "serve.port").write_text("8421")
    _one_voxd_on_8421(monkeypatch)

    def refuse(self: StalePortFile, port: int) -> PortFileCleanup:
        msg = f"cannot remove {tmp_path / 'serve.port'}: read-only"
        raise PortProbeError(msg)

    monkeypatch.setattr(StalePortFile, "discard", refuse)
    mgr = ProcessManager()
    with caplog.at_level("WARNING", logger="punt_vox.setup.service.process"):
        assert mgr.kill_stale_daemon() is True
    assert mgr.port_file_note.startswith("daemon stopped; could not clear serve.port")
    assert "read-only" in mgr.port_file_note
    assert any("serve.port" in r.getMessage() for r in caplog.records)


def test_kill_stale_daemon_with_a_clean_cleanup_has_no_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "serve.port").write_text("8421")
    _one_voxd_on_8421(monkeypatch)
    mgr = ProcessManager()
    assert mgr.kill_stale_daemon() is True
    assert mgr.port_file_note == ""


def test_kill_stale_daemon_aborts_before_killing_when_the_look_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is killed while serve.port cannot even be looked at."""
    killed = _one_voxd_on_8421(monkeypatch)

    def unreadable(cls: type[StalePortFile], path: Path) -> StalePortFile:
        msg = f"cannot read {path}: Permission denied"
        raise PortProbeError(msg)

    monkeypatch.setattr(StalePortFile, "read", classmethod(unreadable))
    with pytest.raises(PortProbeError, match=r"serve\.port"):
        ProcessManager().kill_stale_daemon()
    assert killed == []


# ---------------------------------------------------------------------------
# The port acted on and the pinned file come from one read of one file
# ---------------------------------------------------------------------------


def test_kill_stale_daemon_keeps_a_replacement_published_after_the_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replacement voxd binds and publishes while the old one is probed."""
    (tmp_path / "serve.port").write_text("8421")
    killed = _one_voxd_on_8421(monkeypatch)

    def second_read(self: ProcessManager) -> int | None:
        msg = "the port must come from the pinned read of serve.port"
        raise AssertionError(msg)

    def probe_as_a_replacement_publishes(self: ProcessManager, port: int) -> list[int]:
        PortFile(tmp_path).write(port)
        return [999]

    monkeypatch.setattr(ProcessManager, "read_port_file", second_read)
    monkeypatch.setattr(
        ProcessManager, "find_pid_on_port", probe_as_a_replacement_publishes
    )
    assert ProcessManager().kill_stale_daemon() is True
    assert killed == [999]
    assert (tmp_path / "serve.port").read_text() == "8421"


def test_kill_stale_daemon_probes_the_port_the_pinned_file_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "serve.port").write_text("9000")
    _one_voxd_on_8421(monkeypatch)
    probed: list[int] = []

    def probe(self: ProcessManager, port: int) -> list[int]:
        probed.append(port)
        return [999]

    monkeypatch.setattr(ProcessManager, "find_pid_on_port", probe)
    assert ProcessManager().kill_stale_daemon() is True
    assert probed == [9000]
    assert not (tmp_path / "serve.port").exists()

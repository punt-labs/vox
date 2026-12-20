"""Tests for punt_vox.setup.service.daemon_probe -- what is on the port, who answers."""

from __future__ import annotations

import ipaddress
import socket
import time
from unittest.mock import MagicMock

import pytest
from _lifecycle_fakes import FakeClock, holding_voxd, probe_over

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.health import HealthStatus
from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.clock import Poll
from punt_vox.setup.service.daemon_probe import DaemonProbe
from punt_vox.setup.service.deadline import Deadline
from punt_vox.setup.service.health import HealthTarget
from punt_vox.setup.service.health_request import HealthRequest
from punt_vox.setup.service.port_file_cleanup import PortFileCleanup


def test_voxd_processes_keeps_only_voxd_handles() -> None:
    mgr = MagicMock()
    mgr.find_pid_on_port.return_value = [10, 20]
    voxd = MagicMock()

    def open_voxd(pid: int) -> MagicMock | None:
        return voxd if pid == 20 else None

    mgr.open_voxd.side_effect = open_voxd
    assert probe_over(mgr).voxd_processes() == frozenset({voxd})
    mgr.find_pid_on_port.assert_called_once_with(8421)


def test_broken_port_probe_propagates() -> None:
    mgr = MagicMock()
    mgr.find_pid_on_port.side_effect = PortProbeError("cannot run fuser")
    with pytest.raises(PortProbeError):
        probe_over(mgr).voxd_processes()


def test_off_port_voxd_named_from_serve_port() -> None:
    mgr = MagicMock()
    mgr.read_port_file.return_value = 9000
    mgr.find_pid_on_port.return_value = [900, 901]

    def is_voxd(pid: int) -> bool:
        return pid == 900

    mgr.is_vox_daemon_process.side_effect = is_voxd
    assert probe_over(mgr).off_port_voxd() == frozenset({900})
    mgr.find_pid_on_port.assert_called_once_with(9000)


@pytest.mark.parametrize("port", [None, 8421])
def test_off_port_voxd_empty_without_another_port(port: int | None) -> None:
    mgr = MagicMock()
    mgr.read_port_file.return_value = port
    assert probe_over(mgr).off_port_voxd() == frozenset()
    mgr.find_pid_on_port.assert_not_called()


def test_health_answers_through_the_target() -> None:
    target = MagicMock()
    status = HealthStatus(status="ok", pid=42)
    target.client.return_value.health.return_value = status
    mgr, held = holding_voxd()
    assert probe_over(mgr, target).health(frozenset({held}), 5.0) is status


def test_port_listening_sees_a_bare_listener() -> None:
    """A plain TCP connect, no token: sees listeners fuser cannot attribute."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        target = MagicMock(host="127.0.0.1", port=port)
        assert probe_over(MagicMock(), target).port_listening() is True
    target = MagicMock(host="127.0.0.1", port=port)
    assert probe_over(MagicMock(), target).port_listening() is False


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        OSError(113, "no route"),
    ],
)
def test_port_listening_fails_closed_except_on_refusal(
    failure: OSError, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a refused connection means "nothing listens"."""

    def connect(address: object, timeout: float) -> object:
        raise failure

    monkeypatch.setattr(
        "punt_vox.setup.service.daemon_probe.socket.create_connection", connect
    )
    with pytest.raises(PortProbeError, match="cannot connect"):
        probe_over(MagicMock()).port_listening()


def test_health_miss_keeps_the_last_cause() -> None:
    """The probe remembers why the last gated request got no answer."""
    target = MagicMock()
    rejected = VoxdConnectionError("auth rejected (4401)")
    target.client.return_value.health.side_effect = rejected
    mgr, held = holding_voxd()
    probe = probe_over(mgr, target)
    assert probe.health_miss() is None
    assert probe.health(frozenset({held}), 5.0) is None
    assert probe.health_miss() is rejected


def test_clear_port_file_discards_a_stale_service_port_file() -> None:
    """With no visible voxd on 8421, serve.port naming it is discarded."""
    mgr = MagicMock()
    mgr.find_pid_on_port.return_value = []
    mgr.discard_port_file.return_value = PortFileCleanup.REMOVED
    assert probe_over(mgr).clear_port_file() is PortFileCleanup.REMOVED
    mgr.discard_port_file.assert_called_once_with(8421)


def test_clear_port_file_leaves_the_file_of_a_voxd_on_the_port() -> None:
    """A visible voxd still on 8421 may own serve.port: it is not removed."""
    mgr = MagicMock()
    mgr.find_pid_on_port.return_value = [20]
    mgr.open_voxd.return_value = MagicMock()
    assert probe_over(mgr).clear_port_file() is PortFileCleanup.HELD
    mgr.discard_port_file.assert_not_called()


def test_open_handle_pins_through_the_process_manager() -> None:
    """A handle on a pid that is gone, or not voxd, is None; a voxd is pinned."""
    mgr = MagicMock()
    pinned = MagicMock(pid=42)

    def open_voxd(pid: int) -> MagicMock | None:
        return pinned if pid == 42 else None

    mgr.open_voxd.side_effect = open_voxd
    probe = probe_over(mgr)
    assert probe.open_handle(42) is pinned
    assert probe.open_handle(43) is None


def test_bind_is_read_lazily_inside_the_verb() -> None:
    """An unreadable unit fails when the probe is used, not when built."""

    def unreadable() -> HealthTarget:
        raise PortProbeError("cannot read the unit")

    probe = DaemonProbe(MagicMock(), unreadable, Poll(FakeClock()))
    with pytest.raises(PortProbeError):
        probe.port_listening()


def test_wait_up_returns_the_first_gated_answer() -> None:
    mgr = MagicMock()
    mgr.within.return_value = mgr  # the lookup runs bounded by the poll step
    mgr.find_pid_on_port.return_value = [42]
    mgr.open_voxd.return_value = MagicMock()
    target = MagicMock()
    status = HealthStatus(status="ok", pid=42)
    target.client.return_value.health.side_effect = [
        VoxdConnectionError("binding"),
        status,
    ]
    assert probe_over(mgr, target).wait_up(5.0) is status


def test_wait_up_never_outlives_its_deadline_on_a_hung_health_check() -> None:
    """The install wait: a health request that hangs 5 s cannot carry it past 5 s.

    Each attempt is handed the time that remains as its own bound, and no
    attempt runs once none remains.
    """
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr  # the lookup runs bounded by the poll step
    mgr.find_pid_on_port.return_value = [42]
    mgr.open_voxd.return_value = MagicMock()
    budgets: list[float | None] = []

    def hung(timeout: float | None = None) -> HealthStatus:
        budgets.append(timeout)
        clock.advance(5.0 if timeout is None else min(5.0, timeout))
        msg = "Timeout waiting for response to 'health'"
        raise VoxdProtocolError(msg)

    target = MagicMock()
    target.client.return_value.health.side_effect = hung
    probe = DaemonProbe(mgr, lambda: target, Poll(clock))
    assert probe.wait_up(5.0) is None
    assert clock.monotonic() <= 5.0 + Poll.INTERVAL_S
    assert budgets
    assert all(b is not None and b > 0 for b in budgets)
    assert isinstance(probe.health_miss(), VoxdProtocolError)


def _fast_holders(mgr: MagicMock) -> MagicMock:
    """Make *mgr* see voxd pid 42 on the port at once."""
    mgr.find_pid_on_port.return_value = [42]
    mgr.open_voxd.return_value = MagicMock(pid=42)
    mgr.holds_port.return_value = True
    return mgr


def test_the_re_attribution_before_the_send_is_bounded_too() -> None:
    """The second lookup, just before the token goes out, uses the bounded probe.

    The unbounded process manager keeps 5 s subprocess timeouts; only the one
    ``within()`` returns honours the wait's deadline.
    """
    clock = FakeClock()
    base = MagicMock()

    def slow_unbounded(port: int) -> list[int]:
        clock.advance(5.0)
        return [42]

    base.find_pid_on_port.side_effect = slow_unbounded
    base.within.return_value = _fast_holders(MagicMock())
    status = HealthStatus(status="ok", pid=42)
    target = MagicMock()
    target.client.return_value.health.return_value = status
    probe = DaemonProbe(base, lambda: target, Poll(clock))
    assert probe.wait_up(3.0) is status
    base.find_pid_on_port.assert_not_called()
    assert clock.monotonic() <= 3.0


def test_a_lookup_cut_by_the_deadline_keeps_the_earlier_real_miss() -> None:
    """A hung voxd's miss is not replaced by the lookup the wait's end cut."""
    clock = FakeClock()
    mgr = _fast_holders(MagicMock())
    mgr.within.return_value = mgr
    lookups = [0]

    def lookup(port: int) -> list[int]:
        lookups[0] += 1
        if lookups[0] > 2:  # attribution and re-attribution of step 1 pass
            clock.advance(10.0)
            raise PortProbeError("cannot run lsof: the 0.8s deadline passed")
        return [42]

    mgr.find_pid_on_port.side_effect = lookup
    hung = VoxdProtocolError("Timeout waiting for response to 'health'")

    def health(timeout: float | None = None) -> HealthStatus:
        clock.advance(2.0)
        raise hung

    target = MagicMock()
    target.client.return_value.health.side_effect = health
    probe = DaemonProbe(mgr, lambda: target, Poll(clock))
    assert probe.wait_up(3.0) is None
    assert probe.health_miss() is hung


def test_a_lookup_that_fails_with_time_left_under_the_floor_still_raises() -> None:
    """Only a deadline that expired is a miss; a real lsof failure is not."""
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr

    def fails(port: int) -> list[int]:
        clock.advance(0.5)
        raise PortProbeError("cannot inspect port 8421: lsof exited 1: boom")

    mgr.find_pid_on_port.side_effect = fails
    probe = DaemonProbe(mgr, lambda: MagicMock(), Poll(clock))
    with pytest.raises(PortProbeError, match="boom"):
        probe.wait_up(0.8)


def test_wait_up_records_whether_it_sent_a_health_request() -> None:
    """``health_outcome`` is "asked" only when a request went out in this wait."""
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr

    def cut(port: int) -> list[int]:
        clock.advance(10.0)
        raise PortProbeError("cannot run lsof: the 2s deadline passed")

    mgr.find_pid_on_port.side_effect = cut
    probe = DaemonProbe(mgr, lambda: MagicMock(), Poll(clock))
    assert probe.wait_up(2.0) is None
    assert probe.health_outcome == "unasked"

    asked = _fast_holders(MagicMock())
    asked.within.return_value = asked
    target = MagicMock()
    target.client.return_value.health.side_effect = VoxdConnectionError("refused")
    probe = DaemonProbe(asked, lambda: target, Poll(FakeClock()))
    assert probe.wait_up(1.0) is None
    assert probe.health_outcome == "asked"


def test_a_wait_that_never_sees_voxd_on_the_port_is_refused_not_unasked() -> None:
    """Every look, with time left, found no voxd: the gate refused, time did not."""
    mgr = MagicMock()
    mgr.within.return_value = mgr
    mgr.find_pid_on_port.return_value = []
    target = MagicMock()
    probe = DaemonProbe(mgr, lambda: target, Poll(FakeClock()))
    assert probe.wait_up(2.0) is None
    assert probe.health_outcome == "refused"
    assert "no visible voxd process holds port" in str(probe.health_miss())
    target.client.assert_not_called()


def test_a_re_check_cut_by_the_deadline_keeps_the_earlier_real_miss() -> None:
    """A budget-spent re-check never replaces voxd's own refusal as the reason."""
    clock = FakeClock()
    mgr = _fast_holders(MagicMock())
    mgr.within.return_value = mgr
    lookups = [0]

    def lookup(port: int) -> list[int]:
        lookups[0] += 1
        if lookups[0] == 4:  # step 2's re-check leaves less than the floor
            clock.advance(2.5)
        return [42]

    mgr.find_pid_on_port.side_effect = lookup
    refused = VoxdConnectionError("refused")
    target = MagicMock()
    target.client.return_value.health.side_effect = refused
    probe = DaemonProbe(mgr, lambda: target, Poll(clock))
    assert probe.wait_up(3.0) is None
    assert lookups[0] >= 4
    assert probe.health_miss() is refused
    assert probe.health_outcome == "asked"


def _holder_check_times_out_after(mgr: MagicMock, answered: int) -> None:
    """Let *mgr*'s first *answered* holder checks pass; the rest time out."""
    calls = [0]

    def holds(pid: int, host: str, port: int) -> bool:
        calls[0] += 1
        if calls[0] > answered:
            raise PortProbeError("cannot run lsof: timed out after 0.5 seconds")
        return True

    mgr.holds_port.side_effect = holds


def test_a_holder_check_timeout_with_time_left_keeps_the_earlier_real_miss() -> None:
    """A probe tool failure is not an observation of voxd, whatever time is left."""
    mgr = _fast_holders(MagicMock())
    mgr.within.return_value = mgr
    _holder_check_times_out_after(mgr, answered=1)
    refused = VoxdConnectionError("refused")
    target = MagicMock()
    target.client.return_value.health.side_effect = refused
    probe = DaemonProbe(mgr, lambda: target, Poll(FakeClock()))
    assert probe.wait_up(2.0) is None
    assert mgr.holds_port.call_count > 1
    assert probe.health_miss() is refused
    assert probe.health_outcome == "asked"


def test_holder_checks_that_always_time_out_leave_the_wait_unasked() -> None:
    """voxd is on the port but vox cannot check it: unknown, not absent."""
    mgr = _fast_holders(MagicMock())
    mgr.within.return_value = mgr
    _holder_check_times_out_after(mgr, answered=0)
    target = MagicMock()
    probe = DaemonProbe(mgr, lambda: target, Poll(FakeClock()))
    assert probe.wait_up(2.0) is None
    assert probe.health_outcome == "unasked"
    assert "cannot tell whether" in str(probe.health_miss())
    target.client.assert_not_called()


def test_wait_up_takes_no_late_reply_after_a_slow_holder_lookup() -> None:
    """A slow holder lookup at the tail of the wait leaves no room past it.

    The lookup (lsof/fuser) spends from the same budget as the request: a
    lookup that takes 2.5 s of a 3 s wait leaves the request 0.5 s, so a reply
    that would arrive at 3.5 s is never accepted.
    """
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr
    mgr.open_voxd.return_value = MagicMock(pid=42)
    lookups = [0]

    def slow_lookup(port: int) -> list[int]:
        lookups[0] += 1
        if lookups[0] == 1:
            clock.advance(2.5)
        return [42]

    mgr.find_pid_on_port.side_effect = slow_lookup
    status = HealthStatus(status="ok", pid=42)

    def answers_after_one_second(timeout: float | None = None) -> HealthStatus:
        if timeout is not None and timeout < 1.0:
            clock.advance(timeout)
            msg = "Timeout waiting for response to 'health'"
            raise VoxdProtocolError(msg)
        clock.advance(1.0)
        return status

    target = MagicMock()
    target.client.return_value.health.side_effect = answers_after_one_second
    probe = DaemonProbe(mgr, lambda: target, Poll(clock))
    assert probe.wait_up(3.0) is None
    assert clock.monotonic() <= 3.0 + Poll.INTERVAL_S


def test_wait_up_reads_a_lookup_cut_off_by_its_end_as_no_answer() -> None:
    """A holder lookup the wait's deadline cut short is a miss, not an error."""
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr
    cut = PortProbeError("lsof -ti tcp:8421: the 1s deadline passed")

    def cut_off(port: int) -> list[int]:
        clock.advance(1.0)
        raise cut

    mgr.find_pid_on_port.side_effect = cut_off
    probe = DaemonProbe(mgr, lambda: MagicMock(), Poll(clock))
    assert probe.wait_up(1.0) is None
    assert probe.health_miss() is cut


def test_wait_up_raises_a_lookup_that_failed_with_time_left() -> None:
    """A holder lookup that fails outright still fails the wait."""
    mgr = MagicMock()
    mgr.within.return_value = mgr
    mgr.find_pid_on_port.side_effect = PortProbeError("lsof: not found")
    with pytest.raises(PortProbeError, match="not found"):
        probe_over(mgr).wait_up(5.0)


def test_wait_up_keeps_the_last_real_miss_below_the_floor() -> None:
    """The sliver after the last interval is not spent on a doomed request."""
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr  # the lookup runs bounded by the poll step
    mgr.find_pid_on_port.return_value = [42]
    mgr.open_voxd.return_value = MagicMock()
    target = MagicMock()
    rejected = VoxdConnectionError("auth rejected (4401)")
    target.client.return_value.health.side_effect = rejected
    probe = DaemonProbe(mgr, lambda: target, Poll(clock))
    assert probe.wait_up(1.0) is None
    assert probe.health_miss() is rejected
    budgets = [
        c.kwargs["timeout"] for c in target.client.return_value.health.mock_calls
    ]
    assert min(budgets) >= HealthRequest.MIN_S


def test_within_bounds_the_process_probes_by_the_deadline() -> None:
    mgr = MagicMock()
    deadline = Deadline.never()
    bounded = probe_over(mgr).within(deadline)
    mgr.within.assert_called_once_with(deadline)
    mgr.within.return_value.find_pid_on_port.return_value = []
    assert bounded.voxd_processes() == frozenset()


def test_port_listening_connect_is_cut_to_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    asked: list[float] = []

    def connect(address: object, timeout: float) -> object:
        asked.append(timeout)
        raise ConnectionRefusedError

    monkeypatch.setattr(
        "punt_vox.setup.service.daemon_probe.socket.create_connection", connect
    )
    probe = probe_over(MagicMock()).within(Deadline(lambda: clock[0], 5.0))
    clock[0] = 4.9
    assert probe.port_listening() is False
    assert asked == [pytest.approx(0.1)]


def test_port_listening_after_the_deadline_never_connects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    connect = MagicMock()
    monkeypatch.setattr(
        "punt_vox.setup.service.daemon_probe.socket.create_connection", connect
    )
    probe = probe_over(MagicMock()).within(Deadline(lambda: clock[0], 5.0))
    clock[0] = 6.0
    with pytest.raises(PortProbeError, match="deadline"):
        probe.port_listening()
    connect.assert_not_called()


# ---------------------------------------------------------------------------
# The listener check never waits on a name lookup
# ---------------------------------------------------------------------------


def _stalling_resolver(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make every name lookup stall 6 s, as a hung DNS server would.

    An IP literal is parsed locally, as getaddrinfo does, with no wait.
    Returns the hosts that were looked up by name.
    """
    real = socket.getaddrinfo
    looked_up: list[str] = []

    def stalling(host: object, *args: object, **kwargs: object) -> object:
        try:
            ipaddress.ip_address(str(host))
        except ValueError:
            looked_up.append(str(host))
            time.sleep(6.0)
        return real(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", stalling)
    return looked_up


def test_a_stalling_resolver_cannot_push_status_past_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hostname bind is refused at once; nothing is ever looked up."""
    looked_up = _stalling_resolver(monkeypatch)
    probe = DaemonProbe(
        MagicMock(), lambda: HealthTarget("voxd.example"), Poll(FakeClock())
    )
    started = time.monotonic()
    with pytest.raises(PortProbeError, match="not an IP"):
        probe.within(Deadline(time.monotonic, 5.0)).port_listening()
    assert time.monotonic() - started < 5.0
    assert looked_up == []


def test_an_ip_bind_is_checked_without_any_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked_up = _stalling_resolver(monkeypatch)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        target = MagicMock(host="127.0.0.1", port=server.getsockname()[1])
        assert probe_over(MagicMock(), target).port_listening() is True
    assert looked_up == []

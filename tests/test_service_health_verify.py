"""Unit tests for the post-install health verifier.

``HealthVerifier.verify`` waits for the service manager to report the unit
active, then polls voxd's gated health endpoint through
``DaemonProbe.wait_up`` -- the one poll install, start and restart share. The
contract: return the health snapshot once voxd answers, and raise
``ServiceHealthError`` (never a bare ``RuntimeError``), carrying the last
cause, when the unit never runs or the daemon never serves.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _lifecycle_fakes import FakeClock

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.health import HealthStatus
from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.clock import Poll
from punt_vox.setup.service.daemon_probe import DaemonProbe
from punt_vox.setup.service.health import HealthTarget
from punt_vox.setup.service.health_request import HealthRequest
from punt_vox.setup.service.health_verify import HealthVerifier, ServiceHealthError
from punt_vox.setup.service.launchd import LaunchdBackend
from punt_vox.setup.service.query_answer import QueryAnswer
from punt_vox.setup.service.systemd import PrivilegedRun, SystemdBackend

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.setup.service.backend import InstallableBackend

_SERVICE_PATH = "/Library/LaunchAgents/com.punt-labs.voxd.plist"


def _backend(*, active: bool = True, bind: str = "") -> MagicMock:
    backend = MagicMock()
    backend.is_active_within.return_value = QueryAnswer.of(holds=active)
    backend.installed_bind.return_value = bind
    backend.service_path = _SERVICE_PATH
    return backend


def _probe(answer: HealthStatus | None, miss: Exception | None = None) -> MagicMock:
    probe = MagicMock()
    probe.wait_up.return_value = answer
    probe.health_miss.return_value = miss
    # As DaemonProbe after a wait whose requests went out unanswered.
    probe.health_outcome = "asked"
    probe.target = HealthTarget("")
    probe.poll = Poll(FakeClock())
    return probe


def test_verify_returns_what_the_daemon_reported() -> None:
    status = HealthStatus(status="ok", pid=42, daemon_version="5.0.6")
    probe = _probe(status)

    assert HealthVerifier(_backend(), probe).verify() is status

    probe.wait_up.assert_called_once_with(HealthVerifier.LAUNCH_DEADLINE_S)


def test_verify_raises_service_health_error_on_deadline() -> None:
    """A daemon that never serves raises ``ServiceHealthError``, not RuntimeError.

    The typed error is what lets ``vox install`` degrade gracefully while
    ``vox daemon install`` fails loudly -- both catch by type, not message.
    """
    with pytest.raises(ServiceHealthError, match="never became reachable") as info:
        HealthVerifier(_backend(), _probe(None)).verify()

    # The failure message points the operator at the exact service unit.
    assert _SERVICE_PATH in str(info.value)
    assert "127.0.0.1:8421" in str(info.value)


def test_verify_carries_the_last_health_cause() -> None:
    """The cause is in the message and chained, not discarded."""
    rejected = VoxdConnectionError("auth rejected (4401)")
    with pytest.raises(ServiceHealthError, match=r"auth rejected \(4401\)") as info:
        HealthVerifier(_backend(), _probe(None, rejected)).verify()
    assert info.value.__cause__ is rejected


def test_verify_fails_when_the_unit_never_becomes_active() -> None:
    """An installed unit that is not running is a failure, not success."""
    probe = _probe(HealthStatus(status="ok"))
    with pytest.raises(ServiceHealthError, match="not active"):
        HealthVerifier(_backend(active=False), probe).verify()
    probe.wait_up.assert_not_called()


def test_for_backend_targets_the_installed_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The verifier polls the bind the backend wrote, not the shell's."""
    monkeypatch.setenv("VOXD_BIND", "10.0.0.9")

    def never(self: DaemonProbe, deadline_s: float) -> None:
        return None

    monkeypatch.setattr(DaemonProbe, "wait_up", never)
    verifier = HealthVerifier.for_backend(_backend(bind="10.0.0.5"))
    with pytest.raises(ServiceHealthError, match=r"10\.0\.0\.5:8421"):
        verifier.verify()


def test_service_health_error_is_runtime_error() -> None:
    """``ServiceHealthError`` stays a ``RuntimeError`` subtype for the tuple catch."""
    assert issubclass(ServiceHealthError, RuntimeError)


def test_verify_never_lets_an_active_query_outlive_the_wait() -> None:
    """Each is-active query is bounded by what is left of the 60 s wait."""
    clock = FakeClock()
    probe = _probe(HealthStatus(status="ok"))
    probe.poll = Poll(clock)
    seen: list[tuple[float, float]] = []

    def not_yet(within_s: float) -> QueryAnswer:
        seen.append((clock.monotonic(), within_s))
        return QueryAnswer.of(holds=False)

    backend = _backend()
    backend.is_active_within.side_effect = not_yet
    with pytest.raises(ServiceHealthError, match="not active"):
        HealthVerifier(backend, probe).verify()
    assert seen
    assert all(budget > 0 and at + budget <= 60.0 for at, budget in seen)
    assert clock.monotonic() <= 60.0


def test_verify_waits_out_a_launch_slower_than_ten_seconds() -> None:
    """A unit that runs 14 s and serves 31 s after install is a success.

    Measured on macOS: launchd took 14 s to relaunch voxd after a reinstall,
    and vox.log shows up to 31 s between stop and start. Install must not
    report failure for a daemon that is about to serve.
    """
    clock = FakeClock()
    status = HealthStatus(status="ok", pid=42, daemon_version="5.2.0")
    probe = _probe(None)
    probe.poll = Poll(clock)

    def active_after_14s(within_s: float) -> QueryAnswer:
        clock.advance(min(within_s, 0.1))
        return QueryAnswer.of(holds=clock.monotonic() >= 14.0)

    def serves_at_31s(deadline_s: float) -> HealthStatus | None:
        if clock.monotonic() + deadline_s < 31.0:
            clock.advance(deadline_s)
            return None
        clock.advance(31.0 - clock.monotonic())
        return status

    backend = _backend()
    backend.is_active_within.side_effect = active_after_14s
    probe.wait_up.side_effect = serves_at_31s

    assert HealthVerifier(backend, probe).verify() is status
    assert clock.monotonic() <= 60.0


def test_a_unit_confirmed_too_late_to_ask_is_not_called_unreachable() -> None:
    """The manager confirms the unit with no time left for one health request.

    voxd may already be serving; nothing asked it. The failure says the wait
    ran out, never that voxd "never became reachable".
    """
    clock = FakeClock()
    status = HealthStatus(status="ok", pid=42)
    probe = _probe(None)
    probe.poll = Poll(clock)
    asked: list[float] = []

    def serving(deadline_s: float) -> HealthStatus | None:
        # As DaemonProbe.wait_up: below a request's floor nothing is asked.
        if deadline_s < HealthRequest.MIN_S:
            return None
        asked.append(deadline_s)
        return status

    probe.wait_up.side_effect = serving
    probe.health_outcome = "unasked"  # as DaemonProbe after a wait that asked nothing

    def active_at_59_6(within_s: float) -> QueryAnswer:
        clock.advance(min(within_s, 0.1))
        return QueryAnswer.of(holds=clock.monotonic() >= 59.6)

    backend = _backend()
    backend.is_active_within.side_effect = active_at_59_6
    with pytest.raises(ServiceHealthError) as info:
        HealthVerifier(backend, probe).verify()
    assert "never became reachable" not in str(info.value)
    assert "ran out" in str(info.value)
    assert asked == []


def test_a_lookup_that_eats_the_tail_is_not_called_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The holder lookup uses up the wait, so no health request ever goes out.

    voxd was never asked: the wait ran out, whether voxd serves is unknown.
    """
    monkeypatch.setattr(HealthVerifier, "LAUNCH_DEADLINE_S", 2.0)
    clock = FakeClock()
    mgr = MagicMock()
    mgr.within.return_value = mgr

    def cut(port: int) -> list[int]:
        clock.advance(10.0)
        raise PortProbeError("cannot run lsof: the 2s deadline passed")

    mgr.find_pid_on_port.side_effect = cut
    probe = DaemonProbe(mgr, lambda: HealthTarget(""), Poll(clock))
    with pytest.raises(ServiceHealthError) as info:
        HealthVerifier(_backend(), probe).verify()
    assert "never became reachable" not in str(info.value)
    assert "ran out" in str(info.value)


def test_a_voxd_never_seen_on_the_port_is_reported_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every look, with time left, found no voxd: not found, naming the reason.

    The probe looked again and again and voxd was never there, so the wait
    did not merely run out.
    """
    monkeypatch.setattr(HealthVerifier, "LAUNCH_DEADLINE_S", 2.0)
    mgr = MagicMock()
    mgr.within.return_value = mgr
    mgr.find_pid_on_port.return_value = []
    probe = DaemonProbe(mgr, lambda: HealthTarget(""), Poll(FakeClock()))
    with pytest.raises(ServiceHealthError) as info:
        HealthVerifier(_backend(), probe).verify()
    message = str(info.value)
    assert "voxd was not found serving 127.0.0.1:8421 within the 2s wait" in message
    assert "no visible voxd process holds port 8421" in message
    assert "ran out" not in message
    assert "never became reachable" not in message


def test_holder_checks_that_always_time_out_are_reported_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """voxd sits on the port but its holder check never completes.

    The probe could not tell, so the wait ran out and whether voxd serves is
    unknown; it was not found absent.
    """
    monkeypatch.setattr(HealthVerifier, "LAUNCH_DEADLINE_S", 2.0)
    mgr = MagicMock()
    mgr.within.return_value = mgr
    mgr.find_pid_on_port.return_value = [42]
    mgr.open_voxd.return_value = MagicMock(pid=42)
    mgr.holds_port.side_effect = PortProbeError(
        "cannot run lsof: timed out after 0.5 seconds"
    )
    probe = DaemonProbe(mgr, lambda: HealthTarget(""), Poll(FakeClock()))
    with pytest.raises(ServiceHealthError) as info:
        HealthVerifier(_backend(), probe).verify()
    message = str(info.value)
    assert "ran out before voxd could be asked" in message
    assert "not found serving" not in message


def test_both_phases_share_one_absolute_deadline() -> None:
    """The health poll gets exactly what the manager poll left of the 60 s."""
    clock = FakeClock()
    probe = _probe(HealthStatus(status="ok", pid=42))
    probe.poll = Poll(clock)

    def active_at_20(within_s: float) -> QueryAnswer:
        clock.advance(min(within_s, 0.1))
        return QueryAnswer.of(holds=clock.monotonic() >= 20.0)

    backend = _backend()
    backend.is_active_within.side_effect = active_at_20
    HealthVerifier(backend, probe).verify()
    (budget,) = probe.wait_up.call_args.args
    assert clock.monotonic() + budget == pytest.approx(60.0)


def _systemd_hung(monkeypatch: pytest.MonkeyPatch) -> InstallableBackend:
    monkeypatch.setattr(
        "punt_vox.setup.service.systemd.subprocess.run",
        MagicMock(side_effect=subprocess.TimeoutExpired("systemctl", 0.1)),
    )
    return SystemdBackend(
        lambda: ["/usr/local/bin/voxd"], PrivilegedRun(MagicMock(), lambda: False)
    )


def _launchd_hung(monkeypatch: pytest.MonkeyPatch) -> InstallableBackend:
    monkeypatch.setattr(
        "punt_vox.setup.service.launchctl_query.subprocess.run",
        MagicMock(side_effect=subprocess.TimeoutExpired("launchctl", 0.1)),
    )
    return LaunchdBackend(lambda: ["/usr/local/bin/voxd"])


@pytest.mark.parametrize(
    ("hung", "query"),
    [
        (_systemd_hung, "systemctl is-active voxd"),
        (_launchd_hung, "launchctl list com.punt-labs.voxd"),
    ],
)
def test_verify_names_a_manager_query_that_never_answered(
    monkeypatch: pytest.MonkeyPatch,
    hung: Callable[[pytest.MonkeyPatch], InstallableBackend],
    query: str,
) -> None:
    """A hung systemctl/launchctl is named, not blamed on voxd's logs."""
    backend = hung(monkeypatch)
    probe = _probe(HealthStatus(status="ok"))
    with pytest.raises(ServiceHealthError, match=f"{query} did not answer") as info:
        HealthVerifier(backend, probe).verify()
    assert "daemon logs" not in str(info.value)
    probe.wait_up.assert_not_called()


def _answers_until_the_last_sliver(
    monkeypatch: pytest.MonkeyPatch, target: str, ran: subprocess.CompletedProcess[str]
) -> None:
    """The manager answers every query given a real budget; the last sliver hangs."""

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        timeout = kwargs["timeout"]
        assert isinstance(timeout, float)
        if timeout < 0.3:
            raise subprocess.TimeoutExpired(cmd=argv[0], timeout=timeout)
        return ran

    monkeypatch.setattr(target, run)


@pytest.mark.parametrize("platform", ["systemd", "launchd"])
def test_verify_blames_the_unit_when_only_the_last_sliver_timed_out(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    """Real "inactive" answers, then a cut-short last query -> "not active"."""
    backend: InstallableBackend
    if platform == "systemd":
        ran = subprocess.CompletedProcess(["systemctl"], 3, "inactive\n", "")
        _answers_until_the_last_sliver(
            monkeypatch, "punt_vox.setup.service.systemd.subprocess.run", ran
        )
        backend = SystemdBackend(
            lambda: ["/usr/local/bin/voxd"], PrivilegedRun(MagicMock(), lambda: False)
        )
    else:
        ran = subprocess.CompletedProcess(["launchctl"], 113, "", "")
        _answers_until_the_last_sliver(
            monkeypatch, "punt_vox.setup.service.launchctl_query.subprocess.run", ran
        )
        backend = LaunchdBackend(lambda: ["/usr/local/bin/voxd"])
    probe = _probe(HealthStatus(status="ok"))
    with pytest.raises(ServiceHealthError, match="not active") as info:
        HealthVerifier(backend, probe).verify()
    assert "did not answer" not in str(info.value)
    assert "stopped answering" not in str(info.value)


def test_verify_names_a_manager_that_answered_then_hung(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One real "inactive", then full-budget hangs -> both are named."""
    calls = [0]

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls[0] += 1
        if calls[0] == 1:
            return subprocess.CompletedProcess(argv, 3, "inactive\n", "")
        raise subprocess.TimeoutExpired(cmd=argv[0], timeout=1.0)

    monkeypatch.setattr("punt_vox.setup.service.systemd.subprocess.run", run)
    backend = SystemdBackend(
        lambda: ["/usr/local/bin/voxd"], PrivilegedRun(MagicMock(), lambda: False)
    )
    probe = _probe(HealthStatus(status="ok"))
    with pytest.raises(ServiceHealthError, match="not active") as info:
        HealthVerifier(backend, probe).verify()
    assert (
        "voxd was last seen not active; then systemctl is-active voxd stopped "
        "answering before the 60s wait ended"
    ) in str(info.value)


def test_verify_names_a_launchd_that_answered_then_hung(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real "not loaded, no pid", then launchctl list hangs with a full budget."""
    calls = [0]

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls[0] += 1
        if calls[0] <= 2:  # the first running_within: list, then print
            return subprocess.CompletedProcess(argv, 113, "", "")
        raise subprocess.TimeoutExpired(cmd=argv[0], timeout=1.0)

    monkeypatch.setattr("punt_vox.setup.service.launchctl_query.subprocess.run", run)
    backend = LaunchdBackend(lambda: ["/usr/local/bin/voxd"])
    probe = _probe(HealthStatus(status="ok"))
    with pytest.raises(ServiceHealthError, match="last seen not active") as info:
        HealthVerifier(backend, probe).verify()
    assert (
        "then launchctl list com.punt-labs.voxd stopped answering before the 60s "
        "wait ended"
    ) in str(info.value)


@pytest.mark.parametrize("bind", ["127.0.0.1", "::1", "::1%1", ""])
def test_preflight_accepts_a_bind_health_can_poll(bind: str) -> None:
    HealthVerifier.preflight({"VOXD_BIND": bind})


def test_preflight_refuses_a_scoped_non_loopback_bind_before_anything_is_written() -> (
    None
):
    """fe80::1%2 is refused at status time (the listener tables carry no zone);
    install must refuse it here, with the same reason, not after the unit runs."""
    with pytest.raises(PortProbeError) as refused:
        HealthVerifier.preflight({"VOXD_BIND": "fe80::1%2"})
    assert "fe80::1%2 carries zone 2 on a non-loopback address" in str(refused.value)
    assert "set VOXD_BIND to a loopback or unscoped IP address" in str(refused.value)
    assert "run `vox daemon install`" in str(refused.value)

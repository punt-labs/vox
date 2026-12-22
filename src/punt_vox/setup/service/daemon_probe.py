"""Observe voxd on its port: the processes holding it and who answers health.

Only the service port (``DEFAULT_PORT``) counts toward the lifecycle. A voxd on
another port -- a foreground ``voxd --port 9000`` that left a stale
``serve.port`` -- is named so the operator knows about it, and is never
signalled.

The probe fails closed: when ``fuser``, ``lsof`` or ``ps`` cannot run, or a
connection fails for any reason but a refusal, ``PortProbeError`` propagates;
it is never read as "nothing there".

Two doors send the token, and each has its own gate:

- :meth:`DaemonProbe.health` sends it to a voxd ``lsof``/``fuser`` attributed
  to the port, re-attributed immediately before the request and shown to
  hold the listener itself (``fuser`` lists connected clients too).
- :meth:`DaemonProbe.published_health` sends it before any attribution, so a
  slow ``lsof`` cannot hide a voxd that answers. Its gate
  (:class:`~punt_vox.setup.service.published_health.PublishedHealth`) is what voxd
  itself publishes: ``serve.port`` must name the service port and
  ``serve.pid`` a pid that is alive, this user's and running voxd, both
  files owned by the calling user, the target host must be loopback, and
  the port must accept a connection. The token goes out through no other
  door, and not when any part of that gate fails.
"""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.setup.service.attributed_health import AttributedHealth
from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.clock import Poll, SystemClock
from punt_vox.setup.service.deadline import Deadline
from punt_vox.setup.service.health import HealthTarget
from punt_vox.setup.service.health_request import HealthRequest
from punt_vox.setup.service.port_file_cleanup import PortFileCleanup
from punt_vox.setup.service.process import DEFAULT_PORT, ProcessManager
from punt_vox.setup.service.published_health import PublishedHealth
from punt_vox.setup.service.service_cgroup import ServiceCgroup

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.types.health import HealthStatus
    from punt_vox.setup.service.attributed_health import WaitOutcome
    from punt_vox.setup.service.backend import ProcessHandle, ServiceBackend
    from punt_vox.setup.service.process_identity import ProcessIdentity

__all__ = ["DaemonProbe"]


@final
class DaemonProbe:
    """The real :class:`~punt_vox.setup.service.backend.LifecycleProbe`."""

    __slots__ = ("_deadline", "_miss", "_outcome", "_poll", "_process_mgr", "_target")

    _CONNECT_TIMEOUT_S: ClassVar[float] = 0.5
    # The holder check's own slice of a request's bound. It never reaches
    # into the request's floor, so a slow per-pid lsof cannot stop the
    # request from going out.
    HOLDER_CHECK_S: ClassVar[float] = 0.5
    # The order a wait's outcome only ever climbs: once a request has gone
    # out the wait was "asked", whatever later steps find.
    _RANK: ClassVar[tuple[WaitOutcome, ...]] = ("unasked", "refused", "asked")

    _process_mgr: ProcessManager
    _target: Callable[[], HealthTarget]
    _poll: Poll
    _miss: Exception | None
    _deadline: Deadline
    _outcome: WaitOutcome

    def __new__(
        cls,
        process_mgr: ProcessManager,
        target: Callable[[], HealthTarget],
        poll: Poll,
    ) -> Self:
        """Create a daemon probe."""
        # *target* is resolved on use, not here: the bind is read from the
        # installed unit, and a read failure belongs inside the verb's report.
        self = super().__new__(cls)
        self._process_mgr = process_mgr
        self._target = target
        self._poll = poll
        self._miss = None
        self._deadline = Deadline.never()
        self._outcome = "unasked"
        return self

    @classmethod
    def for_backend(cls, backend: ServiceBackend) -> Self:
        """Return the probe for the daemon *backend* runs, on its installed bind."""
        return cls(
            ProcessManager(),
            lambda: HealthTarget(backend.installed_bind()),
            Poll(SystemClock()),
        )

    def within(self, deadline: Deadline) -> DaemonProbe:
        """Return this probe with every check bounded by *deadline*.

        Each port, process and connect check finishes by *deadline*; one
        started after it raises ``PortProbeError``. The health request takes
        its bound from the caller.
        """
        bounded = DaemonProbe(
            self._process_mgr.within(deadline), self._target, self._poll
        )
        bounded._deadline = deadline
        return bounded

    @property
    def target(self) -> HealthTarget:
        """Return the health target the probe sends its gated request to."""
        return self._target()

    @property
    def poll(self) -> Poll:
        """Return the bounded poll this probe waits with."""
        return self._poll

    def voxd_processes(self) -> frozenset[ProcessHandle]:
        """Return pinned handles on the visible voxd processes on the port."""
        mgr = self._process_mgr
        handles = (mgr.open_voxd(pid) for pid in mgr.find_pid_on_port(DEFAULT_PORT))
        return frozenset(h for h in handles if h is not None)

    def off_port_voxd(self) -> frozenset[int]:
        """Return voxd pids on the port ``serve.port`` names, if not the service's."""
        mgr = self._process_mgr
        port = mgr.read_port_file()
        if port is None or port == DEFAULT_PORT:
            return frozenset()
        pids = mgr.find_pid_on_port(port)
        return frozenset(filter(mgr.is_vox_daemon_process, pids))

    def open_handle(self, pid: int) -> ProcessHandle | None:
        """Return a handle on *pid*; ``None`` when it is gone or is not voxd."""
        return self._process_mgr.open_voxd(pid)

    @staticmethod
    def service_owned(pid: int) -> bool:
        """Return True when systemd counts *pid* in voxd.service's cgroup.

        ``False`` when the process is gone or the host has no ``/proc``
        (macOS, where launchd keeps no cgroup). Any other read failure raises.

        Raises:
            PortProbeError: If process or port ownership cannot be determined safely.
        """
        return ServiceCgroup(pid).counts()

    def clear_port_file(self) -> PortFileCleanup:
        """Remove a stale ``serve.port`` that names the service port.

        Declined (``HELD``) while a visible voxd holds the port, since the
        file may be that voxd's. Removed when it names the service port or
        does not parse (a crash leftover). Returns what it did; raises
        ``PortProbeError`` when the file cannot be read or removed.
        """
        if self.voxd_processes():
            return PortFileCleanup.HELD
        return self._process_mgr.discard_port_file(DEFAULT_PORT)

    def port_listening(self) -> bool:
        """Return True when anything accepts a TCP connection on the port.

        A plain connect with no payload and no token: it sees a listener even
        when its owner is another user, whom ``fuser``/``lsof`` cannot see.
        Only a refusal means "nothing listens"; a timeout, reset or
        unreachable host raises ``PortProbeError``.

        Raises:
            PortProbeError: If process or port ownership cannot be determined safely.
        """
        return self._listening_at(self._target(), self._deadline)

    def _listening_at(self, target: HealthTarget, deadline: Deadline) -> bool:
        """Connect once to *target* within *deadline*; see :meth:`port_listening`."""
        address = (target.host, target.port)
        timeout = deadline.cap(
            self._CONNECT_TIMEOUT_S, f"cannot connect to {address[0]}:{address[1]}"
        )
        try:
            with socket.create_connection(address, timeout=timeout):
                return True
        except ConnectionRefusedError:
            return False
        except OSError as exc:
            msg = f"cannot connect to {address[0]}:{address[1]}: {exc}"
            raise PortProbeError(msg) from exc

    def published_health(self, within_s: float) -> HealthStatus | None:
        """Return voxd's health through the port it published, else ``None``.

        The gate is :class:`PublishedHealth`'s, stated in the module docstring
        above. The bound starts here: reading the installed bind, the connect
        check and the request all spend from *within_s*.
        """
        request = PublishedHealth(
            self,
            self._target,
            self._listening_at,
            Deadline(self._poll.now, within_s),
        )
        health = request.ask()
        self._miss = request.miss
        return health

    def health(
        self, holders: frozenset[ProcessHandle], within_s: float
    ) -> HealthStatus | None:
        """Return voxd's health; send the token only to a visible voxd.

        The gate is :class:`AttributedHealth`'s: with no visible voxd holding
        the port, no connection is made, and the holders are attributed again
        immediately before the token goes out. The request, connect included,
        is cut off after *within_s* seconds, so a hung voxd cannot hold a wait
        past its deadline; the re-check spends from that bound first. ``None``
        is the documented answer for "no health reply"; :meth:`health_miss`
        says why.
        """
        request = AttributedHealth(holders, self, Deadline(self._poll.now, within_s))
        health = request.ask()
        self._miss = request.miss
        return health

    @property
    def port_file(self) -> Path:
        """Return the path of ``serve.port``, the hint voxd publishes."""
        return self._process_mgr.port_file

    def identity_within(self, pid: int, bound: Deadline) -> ProcessIdentity | None:
        """Return *pid*'s identity from a ``ps`` cut to *bound*; ``None`` once gone.

        Raises:
            PortProbeError: If ``ps`` could not run in time.
        """
        return self._process_mgr.within(bound).identity(pid)

    def owner_uid_within(self, pid: int, bound: Deadline) -> int | None:
        """Return the real uid *pid* runs as, from a ``ps`` cut to *bound*.

        ``None`` once the process is gone.

        Raises:
            PortProbeError: If ``ps`` could not run in time.
        """
        return self._process_mgr.within(bound).owner_uid(pid)

    def holds_port(self, pid: int, host: str, bound: Deadline) -> bool:
        """Return True when *pid* itself holds the listener a request to *host* reaches.

        One per-pid check (:meth:`ProcessManager.holds_port`) on its own
        slice of *bound*: at most ``HOLDER_CHECK_S``, and never the part a
        request needs (``HealthRequest.MIN_S``), so the request keeps its
        floor however slow the check is. With no slice left the check is not
        made.

        Raises:
            PortProbeError: If the check cannot be made, or has no time.
        """
        slice_s = min(self.HOLDER_CHECK_S, bound.remaining() - HealthRequest.MIN_S)
        if slice_s <= 0:
            msg = "no time left for the holder check before the request floor"
            raise PortProbeError(msg)
        check = Deadline(self._poll.now, slice_s)
        return self._process_mgr.within(check).holds_port(pid, host, DEFAULT_PORT)

    def health_miss(self) -> Exception | None:
        """Return the last health failure; ``None`` when none has failed."""
        return self._miss

    @property
    def health_outcome(self) -> WaitOutcome:
        """Return what the last :meth:`wait_up` found, short of an answer.

        ``"asked"``: at least one health request went out. ``"refused"``: none
        did, and a look made with time left found no voxd it could attribute
        and ask (none on the port, one that left it or holds no listener, no
        published token) -- :meth:`health_miss` names why. ``"unasked"``:
        none did, and no look was refused with time left -- the wait ran out
        in the holder lookups or before a request's floor, so whether voxd
        serves is unknown.
        """
        return self._outcome

    def wait_up(self, deadline_s: float) -> HealthStatus | None:
        """Poll gated health until voxd answers; ``None`` if it never does.

        Each step -- holder lookup, re-attribution and request -- is bounded
        by what is left of *deadline_s*. The last sliver, below a request's
        floor, is not spent on a request that could only time out: the last
        real miss stays as :meth:`health_miss`, and :attr:`health_outcome`
        says what the wait found.
        """
        self._miss = None
        self._outcome = "unasked"
        return self._poll.first(self._ask_with, deadline_s)

    def _ask_with(self, left: float) -> HealthStatus | None:
        """One poll step: ask the visible voxd when *left* is worth a request.

        The holder lookup, the re-attribution before the send and the request
        all run inside one deadline of *left* seconds, on a probe bounded by
        it, so no step outlasts the wait and no reply after its end counts.
        A step the deadline cut short is no answer: it keeps the miss an
        earlier step recorded. A lookup that failed while time was left
        raises ``PortProbeError``.
        """
        if left < HealthRequest.MIN_S:
            return None
        bound = Deadline(self._poll.now, left)
        try:
            return self._ask_inside(bound)
        except PortProbeError as exc:
            self._cut_short(exc, bound)
            return None

    def _ask_inside(self, bound: Deadline) -> HealthStatus | None:
        """Look up the holders and ask them, each step on a probe cut to *bound*.

        The outcome is recorded here, on the wait's own probe.
        """
        bounded = self.within(bound)
        holders = bounded.voxd_processes()
        if bound.remaining() < HealthRequest.MIN_S:
            return None
        request = AttributedHealth(holders, bounded, bound)
        health = request.ask()
        # A refusal the bound caused says nothing about voxd: it never
        # replaces an earlier real miss, and leaves the outcome as it was.
        self._miss = request.miss_over(self._miss)
        rank = self._RANK
        self._outcome = rank[
            max(rank.index(self._outcome), rank.index(request.finding))
        ]
        return health

    def _cut_short(self, exc: PortProbeError, bound: Deadline) -> None:
        """Record a lookup *bound* cut off; re-raise one that failed with time left.

        A cut lookup is no answer, so it never replaces a real miss an
        earlier step recorded (a hung voxd's timeout stays the reason).
        """
        if bound.remaining() > 0.0:
            raise exc
        if self._miss is None:
            self._miss = exc

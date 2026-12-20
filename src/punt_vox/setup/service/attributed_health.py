"""Ask a voxd that ``lsof``/``fuser`` attributed to the port for health.

The attributed door for the token: the holders were seen on the service port
as voxd processes, and are attributed again immediately before the token
goes out, so a process that took the port between attribution and the
request is never sent it. Being on the port is not holding it: Linux
``fuser`` lists every process with a socket on the port, connected clients
and a draining daemon whose listener is already closed alike, so each holder
must also be shown to hold the listener itself (one bounded per-pid check)
before the send. With no visible holder nothing is sent. The re-check spends
from the request's own bound, and the request gets what is left.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Literal, Self, final

from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.health import DaemonNotUpError
from punt_vox.setup.service.health_request import HealthRequest
from punt_vox.setup.service.not_asked import NotAskedError
from punt_vox.setup.service.process import DEFAULT_PORT

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.core.types.health import HealthStatus
    from punt_vox.setup.service.backend import ProcessHandle
    from punt_vox.setup.service.daemon_probe import DaemonProbe
    from punt_vox.setup.service.deadline import Deadline

__all__ = ["AttributedHealth"]

# What a health wait found short of an answer; see DaemonProbe.health_outcome.
type WaitOutcome = Literal["asked", "refused", "unasked"]


@final
class AttributedHealth:
    """One gated health request to the voxd *holders* attributed to the port."""

    __slots__ = ("_bound", "_finding", "_holders", "_miss", "_probe")

    # The finding of a request that reached the send, by whether it went out.
    _SENT: ClassVar[Mapping[bool, WaitOutcome]] = {True: "asked", False: "refused"}

    _holders: frozenset[ProcessHandle]
    _probe: DaemonProbe
    _bound: Deadline
    _miss: Exception | None
    _finding: WaitOutcome

    def __new__(
        cls, holders: frozenset[ProcessHandle], probe: DaemonProbe, bound: Deadline
    ) -> Self:
        """Create the request: *probe* re-attributes the port before the send."""
        self = super().__new__(cls)
        self._holders = holders
        self._probe = probe
        self._bound = bound
        self._miss = None
        self._finding = "unasked"
        return self

    @property
    def miss(self) -> Exception | None:
        """Return why no answer came; ``None`` after an answer."""
        return self._miss

    @property
    def finding(self) -> WaitOutcome:
        """Return what :meth:`ask` found about voxd, decided when it was found.

        "asked": the request went out, answered or not. "refused": the gate
        saw voxd absent -- no voxd on the port, one that left it or holds no
        listener there, no readable published token. "unasked": nothing was
        learned about voxd -- the re-check spent the budget, or a probe tool
        (``lsof``, ``ps``) failed or timed out, however much time was left.
        """
        return self._finding

    def miss_over(self, earlier: Exception | None) -> Exception | None:
        """Return the miss a wait reports after this request, given *earlier*.

        A miss that observed voxd is the latest word and replaces *earlier*;
        one the bound caused is kept only when there was no *earlier* miss.
        """
        if self._finding == "unasked":
            return earlier or self._miss
        return self._miss

    def ask(self) -> HealthStatus | None:
        """Return voxd's health, or ``None`` with :attr:`miss` set."""
        if not self._holders:
            self._miss = DaemonNotUpError(
                f"no visible voxd process holds port {DEFAULT_PORT}"
            )
            self._finding = "refused"
            return None
        # The bind is resolved before the re-check so an unreadable unit is
        # reported as such, not as a spent budget.
        target = self._probe.target
        unasked = self._unasked(target.host)
        if unasked is not None:
            self._miss = unasked
            return None
        request = HealthRequest(target, self._bound)
        health = request.send()
        self._miss = request.miss
        # A missing or unreadable serve.token stops the send before any
        # connection: voxd has not published it, an observation of voxd.
        self._finding = self._SENT[not isinstance(self._miss, DaemonNotUpError)]
        return health

    def _unasked(self, host: str) -> NotAskedError | None:
        """Attribute the port again, immediately before the token goes out.

        Returns why no request may be sent -- a holder seen at attribution no
        longer holds the port, as the same pinned process, a holder that has
        no listener on it, or less than a request's floor left -- or ``None``
        when voxd may be asked. The floor is checked before the holder proof
        and again after it: the proof runs on its own slice, but a read can
        overrun its slice (the last ``/proc`` fd, ``lsof`` finishing as its
        timeout fires), and a request sent with less than the floor would
        read a voxd that answers as unresponsive.
        """
        if left := self._holders - self._probe.voxd_processes():
            self._finding = "refused"
            return NotAskedError.left_port(h.pid for h in left)
        if self._bound.remaining() < HealthRequest.MIN_S:
            return NotAskedError.budget_spent()
        unlistening = self._without_listener(host)
        if unlistening is not None:
            return unlistening
        if self._bound.remaining() < HealthRequest.MIN_S:
            return NotAskedError.budget_spent()
        return None

    def _without_listener(self, host: str) -> NotAskedError | None:
        """Return why a holder is not the listener a request to *host* reaches.

        ``None`` when every holder is.
        """
        for holder in self._holders:
            try:
                holds = self._probe.holds_port(holder.pid, host, self._bound)
            except PortProbeError as exc:
                # A tool failure or timeout says nothing about voxd.
                return NotAskedError.holder_uncheckable(str(exc))
            if not holds:
                self._finding = "refused"
                return NotAskedError.not_listening(holder.pid)
        return None

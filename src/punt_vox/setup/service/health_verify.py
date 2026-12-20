"""Post-install health verification: poll voxd until it serves or fail loud.

``launchctl``/``systemctl`` registration proves only that the job is
scheduled, not that voxd bound its port and stayed up. This module owns the
post-install poll that closes that gap and the typed error it raises so the
two callers can diverge: ``vox daemon install`` lets ``ServiceHealthError``
propagate (loud non-zero exit), while the best-effort marketplace ``vox
install`` catches it and degrades to a skip.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.paths import log_dir as _paths_log_dir
from punt_vox.setup.service.backend import PortProbeError
from punt_vox.setup.service.daemon_probe import DaemonProbe
from punt_vox.setup.service.deadline import Deadline
from punt_vox.setup.service.listen_address import ListenAddress
from punt_vox.setup.service.process import DEFAULT_PORT
from punt_vox.setup.service.voxd_bind import VoxdBind

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.core.types.health import HealthStatus
    from punt_vox.setup.service.backend import InstallableBackend
    from punt_vox.setup.service.query_answer import QueryAnswer

logger = logging.getLogger(__name__)

__all__ = ["HealthVerifier", "ServiceHealthError"]


@final
class ServiceHealthError(RuntimeError):
    """voxd registered with the service manager but never answered health.

    Raised when ``launchctl``/``systemctl`` accepts the job yet the health
    poll exhausts its deadline -- the silent-down failure mode (bad env, a
    broken ``voxd`` binary, port contention). A ``RuntimeError`` subtype so it
    reads as an operational failure, but a *distinct* type so the caller can
    catch it precisely: ``vox daemon install`` lets it propagate (loud exit),
    the best-effort marketplace ``vox install`` catches it and skips. The
    sibling ``LaunchctlError`` is the bring-up analogue; this is its serve-time
    counterpart.
    """

    __slots__ = ()


@final
class HealthVerifier:
    """Wait for a freshly installed unit to run and serve, or fail with why."""

    __slots__ = ("_backend", "_probe")

    # How long a freshly launched voxd gets to run and answer health, shared
    # by install and ``vox daemon start``/``restart``. Registration proves only
    # that the job is scheduled, not that voxd bound its port and stayed up, so
    # the wait ends at a health answer. vox.log on macOS shows up to 31 s
    # between ``voxd stopped`` and ``voxd starting`` across restarts; a shorter
    # wait reports failure for a daemon that is about to serve.
    LAUNCH_DEADLINE_S: ClassVar[float] = 60.0

    # The headline for a wait that ended without an answer, keyed by what the
    # probe found (DaemonProbe.health_outcome). Only a sent request can show
    # voxd unreachable; a refused gate with time left means voxd was looked
    # for and not found; a wait that ran out asked nothing and knows nothing.
    _UNANSWERED: ClassVar[Mapping[str, str]] = {
        "asked": (
            "voxd registered but never became reachable within {wait} on "
            "{where}{cause}. Service: {service}. Check the daemon logs in {logs}."
        ),
        "refused": (
            "voxd was not found serving {where} within the {wait} wait: no "
            "health request could be sent{cause}. Service: {service}. Check "
            "the daemon logs in {logs}."
        ),
        "unasked": (
            "the {wait} verification wait ran out before voxd could be asked "
            "for health{cause}, so whether voxd serves on {where} is unknown. "
            "Service: {service}. Run `vox daemon status`."
        ),
    }

    _backend: InstallableBackend
    _probe: DaemonProbe

    def __new__(cls, backend: InstallableBackend, probe: DaemonProbe) -> Self:
        """Create a health verifier."""
        # *backend* reports whether the unit runs and names the unit file the
        # failure message points at; *probe* targets the daemon the backend
        # runs (its installed bind, the service port, the run-file token).
        self = super().__new__(cls)
        self._backend = backend
        self._probe = probe
        return self

    @classmethod
    def for_backend(cls, backend: InstallableBackend) -> Self:
        """Return the verifier for the daemon *backend* just installed."""
        return cls(backend, DaemonProbe.for_backend(backend))

    @staticmethod
    def preflight(environ: Mapping[str, str]) -> None:
        """Refuse, before install writes anything, a unit health cannot poll.

        The unit carries ``VOXD_BIND`` from *environ* verbatim, and health
        polls only an IP address whose listener the status reading can
        attribute; a name, or a scoped non-loopback address such as
        ``fe80::1%2`` (the listener tables carry no zone), raises
        ``PortProbeError`` here, with the reason status would give, rather
        than after keys, directories, and the unit are written.

        Raises:
            PortProbeError: If health could not poll, or attribute, the bind.
        """
        host = VoxdBind.from_environ(environ).poll_host()
        try:
            ListenAddress(host, DEFAULT_PORT)
        except ValueError as exc:
            raise PortProbeError(str(exc)) from exc

    def verify(self) -> HealthStatus:
        """Wait for the unit to be active and voxd to answer; return its health.

        Without this, ``install()`` reports success for a unit that never ran
        or a daemon that died on startup -- the silent-down failure mode.
        Raise ``ServiceHealthError``, chained to the last health failure, so
        the caller can surface a non-zero exit (or degrade gracefully).

        Raises:
            ServiceHealthError: If the service is inactive or its health endpoint is
                unavailable.
        """
        # One absolute deadline covers both steps: each is-active query, and
        # then the health poll (holder lookup, re-attribution and request),
        # gets only what is left of it, so a slow systemctl/launchctl or lsof
        # cannot carry install past its bound.
        bound = Deadline(self._probe.poll.now, self.LAUNCH_DEADLINE_S)
        active = self._probe.poll.answer_within(
            self._backend.is_active_within, bound.remaining()
        )
        if not active.holds:
            raise ServiceHealthError(self._inactive(active))
        status = self._probe.wait_up(bound.remaining())
        if status is not None:
            return status
        miss = self._probe.health_miss()
        raise ServiceHealthError(self._unreachable(miss)) from miss

    def _inactive(self, answer: QueryAnswer) -> str:
        """Return the never-active message: a hung manager, or a unit not running."""
        service = self._backend.service_path
        wait = f"{self.LAUNCH_DEADLINE_S:.0f}s"
        if answer.timed_out:
            return (
                f"{answer.unanswered} did not answer within the {wait} wait after "
                "install: the service manager is not responding, so whether voxd "
                f"runs is unknown. Service: {service}."
            )
        if answer.stalled:
            seen = (
                f"voxd was last seen not active; then {answer.stalled} stopped "
                f"answering before the {wait} wait ended"
            )
        else:
            seen = f"voxd is not active {wait} after install"
        return (
            f"{seen}. Service: {service}. Check the daemon logs in {_paths_log_dir()}."
        )

    def _unreachable(self, miss: Exception | None) -> str:
        """Return why voxd was not confirmed serving, naming the last failure.

        The headline follows what the probe found: a request that went out
        unanswered, a gate that refused every look made with time left, or a
        wait that ran out before voxd could be asked.
        """
        target = self._probe.target
        return self._UNANSWERED[self._probe.health_outcome].format(
            wait=f"{self.LAUNCH_DEADLINE_S:.0f}s",
            where=f"{target.host}:{target.port}",
            cause="" if miss is None else f" (last error: {miss})",
            service=self._backend.service_path,
            logs=_paths_log_dir(),
        )

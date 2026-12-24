"""Settings changes sent to the daemon, and held until it takes them."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.held_settings import HeldSettings
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.client_timeout import VoxdTimeoutError
from punt_vox.core.types.session_settings import (
    InvalidSettingsRequestError,
    SettingsReply,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.settings_exchange import SettingsSender
    from punt_vox.core.types.session_settings import SettingsRequest

__all__ = ["SettingsDelivery"]

logger = logging.getLogger(__name__)

_FIRST_DELAY = 1.0
# The wait between attempts is capped; the number of attempts never is.
_DELAY_CAP = 30.0


@final
class SettingsDelivery:
    """Send each setting the user chose and keep it until the daemon has written it.

    A choice made while voxd is down is still the user's choice. A *patient*
    delivery holds it and sends it again, waiting 1, 2, 4 ... seconds up to 30
    between attempts, for as long as it takes. A newer choice replaces the held
    ones it overwrites; the rest land first, in the order they were made. An
    impatient one (a shell command, which has no later to retry in) reports the
    failure instead. The daemon refusing a change, or answering something
    unreadable, ends that change: retrying cannot make the files accept it.
    Every send, first or repeated, takes the same lock, so a held change never
    reaches the daemon after a newer choice.

    A request the daemon never answered may have been applied, but each request
    sets an absolute value, so sending it again is safe. A change the daemon
    refuses after it was held cannot be told to the caller that made it; the
    next reply carries it as a warning instead.
    """

    __slots__ = (
        "_client_factory",
        "_failures",
        "_held",
        "_lock",
        "_on_written",
        "_patient",
        "_pause",
        "_wire",
        "_worker",
    )

    _client_factory: Callable[[], SettingsSender]
    _on_written: Callable[[], object]
    _patient: bool
    _pause: Callable[[float], object]
    _lock: threading.Lock  # guards _held, _failures and _worker.
    _wire: threading.Lock  # one request on the wire at a time.
    _held: HeldSettings
    _failures: list[str]  # held changes the daemon later refused, not yet told.
    _worker: threading.Thread | None  # None: nothing is waiting to be sent.

    def __new__(
        cls,
        client_factory: Callable[[], SettingsSender],
        on_written: Callable[[], object],
        *,
        patient: bool,
        pause: Callable[[float], object] = time.sleep,
    ) -> Self:
        """Create a delivery through *client_factory*, waiting with *pause*.

        *on_written* runs each time the daemon writes a change.
        """
        self = super().__new__(cls)
        self._client_factory = client_factory
        self._on_written = on_written
        self._patient = patient
        self._pause = pause
        self._lock = threading.Lock()
        self._wire = threading.Lock()
        self._held = HeldSettings()
        self._failures = []
        self._worker = None
        return self

    def keep(self, request: SettingsRequest) -> None:
        """Hold *request* until it lands, replacing the held ones it overwrites."""
        with self._lock:
            self._held.add(request)
            if self._worker is None:
                self._worker = threading.Thread(
                    target=self._run, name="vox-settings-retry", daemon=True
                )
                self._worker.start()

    def deliver_built(self, build: Callable[[], SettingsRequest]) -> SettingsReply:
        """Deliver the request *build* makes; one built wrongly is an error reply."""
        try:
            request = build()
        except InvalidSettingsRequestError as exc:
            return SettingsReply(error=str(exc))
        return self.deliver(request)

    def deliver(self, request: SettingsRequest) -> SettingsReply:
        """Send *request* now and answer in-band, never raising.

        Held changes it does not overwrite are sent first. The reply says what
        was written, why nothing was, or (patient) that the change is held
        until voxd is back.
        """
        with self._wire:
            try:
                with self._lock:
                    earlier = self._held.before(request)
                self._send_held(earlier)
                reply = self._client_factory().session_settings(request)
            except (VoxdConnectionError, VoxdTimeoutError) as exc:
                return self._unreachable(request, str(exc))
            except VoxdProtocolError as exc:
                return SettingsReply(error=str(exc))
            if reply.error is None:
                with self._lock:
                    self._held.settle(request)
        if reply.error is None:
            self._on_written()
        return self._with_failures(reply)

    def settle(self) -> None:
        """Block until nothing is held any more."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join()

    def _with_failures(self, reply: SettingsReply) -> SettingsReply:
        """Return *reply* carrying the refusals of changes held earlier, once."""
        with self._lock:
            failures, self._failures = self._failures, []
        if not failures:
            return reply
        told = "; ".join(failures)
        warning = told if reply.warning is None else f"{reply.warning}; {told}"
        return replace(reply, warning=warning)

    def _unreachable(self, request: SettingsRequest, why: str) -> SettingsReply:
        """Hold *request* for retry and say so; an impatient delivery reports *why*."""
        if not self._patient:
            return SettingsReply(error=why)
        self.keep(request)
        return SettingsReply(
            warning=f"{why}. Your change is kept and retried until voxd takes it."
        )

    def _run(self) -> None:
        """Send what is held, backing off while the daemon is unreachable."""
        delay = _FIRST_DELAY
        while self._has_work():
            try:
                with self._wire:
                    with self._lock:
                        held = self._held.snapshot()
                    self._send_held(held)
            except (VoxdConnectionError, VoxdTimeoutError):
                self._pause(delay)
                delay = min(delay * 2, _DELAY_CAP)
            else:
                delay = _FIRST_DELAY

    def _has_work(self) -> bool:
        """Return whether anything is held; when nothing is, retire the worker."""
        with self._lock:
            if len(self._held):
                return True
            self._worker = None
            return False

    def _send_held(self, held: tuple[SettingsRequest, ...]) -> None:
        """Send *held* in order; the caller holds the wire.

        Each one the daemon answers stops being held, taken or refused.

        Raises:
            VoxdConnectionError: If the daemon is unreachable.
            VoxdTimeoutError: If the daemon does not answer in time.
        """
        for request in held:
            try:
                refusal = self._client_factory().session_settings(request).error
            except VoxdTimeoutError:
                raise
            except VoxdProtocolError as exc:
                refusal = str(exc)
            with self._lock:
                self._held.discard(request)
            if refusal is None:
                self._on_written()
            else:
                self._fail(request.setting, refusal)

    def _fail(self, setting: str, why: str) -> None:
        """Remember that a held change to *setting* was refused, to tell the user."""
        logger.warning("held %s change not applied: %s", setting, why)
        with self._lock:
            self._failures.append(f"{setting} change not applied: {why}")

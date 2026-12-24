"""Settings changes sent to the daemon, and held until it takes them."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
)
from punt_vox.core.client_timeout import VoxdTimeoutError
from punt_vox.core.types.session_settings import SettingsReply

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
    between attempts, for as long as it takes; a newer choice for the same
    setting replaces the held one. An impatient one (a shell command, which has
    no later to retry in) reports the failure instead. The daemon refusing a
    change, or answering something unreadable, ends that change: retrying cannot
    make the files accept it. Every send, first or repeated, takes the same
    lock, so a held change never reaches the daemon after a newer choice.

    A request the daemon never answered may have been applied, but each request
    sets an absolute value, so sending it again is safe. A change the daemon
    refuses after it was held cannot be told to the caller that made it; the
    next reply carries it as a warning instead.
    """

    __slots__ = (
        "_client_factory",
        "_failures",
        "_lock",
        "_on_written",
        "_patient",
        "_pause",
        "_pending",
        "_wire",
        "_worker",
    )

    _client_factory: Callable[[], SettingsSender]
    _on_written: Callable[[], object]
    _patient: bool
    _pause: Callable[[float], object]
    _lock: threading.Lock  # guards _pending and _worker.
    _wire: threading.Lock  # one request on the wire at a time.
    _pending: dict[str, SettingsRequest]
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
        self._pending = {}
        self._failures = []
        self._worker = None
        return self

    def keep(self, request: SettingsRequest) -> None:
        """Hold *request* until it lands, replacing an older one for its setting."""
        with self._lock:
            self._pending[self._key(request)] = request
            if self._worker is None:
                self._worker = threading.Thread(
                    target=self._run, name="vox-settings-retry", daemon=True
                )
                self._worker.start()

    def deliver(self, request: SettingsRequest) -> SettingsReply:
        """Send *request* now and answer in-band, never raising.

        The reply says what was written, why nothing was, or (patient) that
        the change is held until voxd is back.
        """
        with self._wire:
            try:
                reply = self._client_factory().session_settings(request)
            except (VoxdConnectionError, VoxdTimeoutError) as exc:
                return self._unreachable(request, str(exc))
            except VoxdProtocolError as exc:
                return SettingsReply(error=str(exc))
            if reply.error is None:
                with self._lock:
                    self._pending.pop(self._key(request), None)
        if reply.error is None:
            self._on_written()
        return self._with_failures(reply)

    def _with_failures(self, reply: SettingsReply) -> SettingsReply:
        """Return *reply* carrying the refusals of changes held earlier, once."""
        with self._lock:
            failures, self._failures = self._failures, []
        if not failures:
            return reply
        told = "; ".join(failures)
        warning = told if reply.warning is None else f"{reply.warning}; {told}"
        return SettingsReply(
            notify=reply.notify, speak=reply.speak, error=reply.error, warning=warning
        )

    def _unreachable(self, request: SettingsRequest, why: str) -> SettingsReply:
        """Hold *request* for retry and say so; an impatient delivery reports *why*."""
        if not self._patient:
            return SettingsReply(error=why)
        self.keep(request)
        return SettingsReply(
            warning=f"{why}. Your change is kept and retried until voxd takes it."
        )

    @staticmethod
    def _key(request: SettingsRequest) -> str:
        """Return the setting *request* changes."""
        return "notify" if request.notify is not None else "speak"

    def settle(self) -> None:
        """Block until nothing is held any more."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join()

    def _run(self) -> None:
        """Send what is held, backing off while the daemon is unreachable."""
        delay = _FIRST_DELAY
        while True:
            with self._lock:
                held = dict(self._pending)
                if not held:
                    self._worker = None
                    return
            if self._send_all(held):
                delay = _FIRST_DELAY
                continue
            self._pause(delay)
            delay = min(delay * 2, _DELAY_CAP)

    def _send_all(self, held: dict[str, SettingsRequest]) -> bool:
        """Send each held request; return False when the daemon was unreachable."""
        for key, request in held.items():
            with self._wire:
                if not self._is_current(key, request):
                    continue
                try:
                    reply = self._client_factory().session_settings(request)
                except (VoxdConnectionError, VoxdTimeoutError):
                    return False
                except VoxdProtocolError as exc:
                    logger.warning("settings change %s not applied: %s", key, exc)
                    self._fail(key, str(exc))
                    reply = None
                self._release(key, request)
            self._report(key, reply)
        return True

    def _report(self, key: str, reply: SettingsReply | None) -> None:
        """Log a refused change; tell the caller a landed one was written."""
        if reply is None:
            return
        if reply.error is not None:
            logger.warning("settings change %s refused: %s", key, reply.error)
            self._fail(key, reply.error)
        else:
            self._on_written()

    def _fail(self, key: str, why: str) -> None:
        """Remember that the held change to *key* was refused, to tell the user."""
        with self._lock:
            self._failures.append(f"{key} change not applied: {why}")

    def _is_current(self, key: str, request: SettingsRequest) -> bool:
        """Return whether *request* is still the held choice for *key*."""
        with self._lock:
            return self._pending.get(key) is request

    def _release(self, key: str, request: SettingsRequest) -> None:
        """Stop holding *request* unless a newer choice has replaced it."""
        with self._lock:
            if self._pending.get(key) is request:
                del self._pending[key]

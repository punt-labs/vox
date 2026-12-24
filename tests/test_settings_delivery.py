"""Tests for punt_vox.client.settings_delivery -- a change made while voxd is down."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import final

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
)
from punt_vox.core.client_timeout import VoxdTimeoutError
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.vibe import VibeChange

_ROOT = Path("/work/repo")


@final
class _FlakySender:
    """A daemon that is unreachable for the first *down* requests, then answers."""

    def __init__(self, down: int, refuse: str | None = None) -> None:
        self._down = down
        self._refuse = refuse
        self.requests: list[SettingsRequest] = []

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        self.requests.append(request)
        if len(self.requests) <= self._down:
            raise VoxdConnectionError("voxd is not running")
        if self._refuse is not None:
            return SettingsReply(error=self._refuse)
        return SettingsReply(notify=request.notify, speak=request.speak)


@final
class _GatedSender:
    """A daemon that stays unreachable until the test brings it up."""

    def __init__(self) -> None:
        self.up = False
        self.landed: list[SettingsRequest] = []

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        if not self.up:
            raise VoxdConnectionError("voxd is not running")
        self.landed.append(request)
        return SettingsReply(notify=request.notify, speak=request.speak)


@final
class _Pauses:
    """Record each backoff pause instead of sleeping."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def _exchange(
    sender: _FlakySender, pauses: _Pauses, landed: list[str]
) -> tuple[SettingsExchange, SettingsDelivery]:
    def on_written() -> None:
        landed.append("x")

    retry = SettingsDelivery(lambda: sender, on_written, patient=True, pause=pauses)
    return SettingsExchange(lambda: _ROOT, retry), retry


def test_a_change_made_while_voxd_is_down_is_kept_and_lands_later() -> None:
    sender, pauses = _FlakySender(down=3), _Pauses()
    landed: list[str] = []
    exchange, retry = _exchange(sender, pauses, landed)

    reply = exchange.send("notify", "c")
    retry.settle()

    assert reply.error is None
    assert reply.warning is not None
    assert "retr" in reply.warning
    assert sender.requests[-1] == SettingsRequest(repo=str(_ROOT), notify="c")
    assert len(sender.requests) == 4
    assert landed == ["x"]


def test_the_wait_between_attempts_doubles_and_is_capped_never_the_attempts() -> None:
    sender, pauses = _FlakySender(down=12), _Pauses()
    exchange, retry = _exchange(sender, pauses, [])

    exchange.send("speak", "n")
    retry.settle()

    assert pauses.delays[:6] == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0]
    assert set(pauses.delays[5:]) == {30.0}
    assert len(sender.requests) == 13


def test_a_newer_choice_for_the_same_setting_replaces_the_pending_one() -> None:
    sender = _GatedSender()
    retry = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send("notify", "y")
    exchange.send("notify", "n")
    sender.up = True
    retry.settle()

    assert sender.landed == [SettingsRequest(repo=str(_ROOT), notify="n")]


def test_a_choice_the_daemon_takes_directly_cancels_an_older_held_one() -> None:
    sender = _GatedSender()
    retry = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send("speak", "y")
    sender.up = True
    exchange.send("speak", "n")
    retry.settle()

    assert sender.landed[-1] == SettingsRequest(repo=str(_ROOT), speak="n")


def test_both_settings_pending_at_once_both_land() -> None:
    sender = _GatedSender()
    retry = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send("notify", "c")
    exchange.send("speak", "n")
    sender.up = True
    retry.settle()

    assert SettingsRequest(repo=str(_ROOT), notify="c") in sender.landed
    assert SettingsRequest(repo=str(_ROOT), speak="n") in sender.landed


def test_a_refusal_from_the_files_stops_the_retry() -> None:
    sender, pauses = _FlakySender(down=1, refuse="vox.md unreadable"), _Pauses()
    exchange, retry = _exchange(sender, pauses, [])

    exchange.send("speak", "y")
    retry.settle()

    assert len(sender.requests) == 2


def test_a_protocol_fault_on_retry_stops_the_retry() -> None:
    @final
    class _Garbled:
        def __init__(self) -> None:
            self.calls = 0

        def session_settings(self, request: SettingsRequest) -> SettingsReply:
            self.calls += 1
            if self.calls == 1:
                raise VoxdConnectionError("voxd is not running")
            raise VoxdProtocolError("bad reply")

    sender = _Garbled()
    retry = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send("notify", "y")
    retry.settle()

    assert sender.calls == 2


def test_an_exchange_without_retry_reports_the_failure_as_an_error() -> None:
    sender = _FlakySender(down=1)
    delivery = SettingsDelivery(lambda: sender, lambda: None, patient=False)
    exchange = SettingsExchange(lambda: _ROOT, delivery)

    reply = exchange.send("notify", "y")

    assert reply.error == "voxd is not running"
    assert len(sender.requests) == 1


def test_a_request_voxd_never_answers_is_kept_and_retried() -> None:
    @final
    class _Silent:
        def __init__(self) -> None:
            self.calls = 0

        def session_settings(self, request: SettingsRequest) -> SettingsReply:
            self.calls += 1
            if self.calls == 1:
                raise VoxdTimeoutError("Timeout waiting for response")
            return SettingsReply(notify=request.notify)

    sender = _Silent()
    delivery = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )

    reply = SettingsExchange(lambda: _ROOT, delivery).send("notify", "y")
    delivery.settle()

    assert reply.error is None
    assert reply.warning is not None
    assert sender.calls == 2


def test_a_change_refused_on_retry_is_told_to_the_user_on_the_next_reply() -> None:
    @final
    class _FlipsToRefusal:
        def __init__(self) -> None:
            self.calls = 0

        def session_settings(self, request: SettingsRequest) -> SettingsReply:
            self.calls += 1
            if self.calls == 1:
                raise VoxdConnectionError("voxd is not running")
            if request.notify is not None:
                return SettingsReply(error="vox.local.md unreadable")
            return SettingsReply(speak=request.speak)

    sender = _FlipsToRefusal()
    delivery = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, delivery)

    exchange.send("notify", "c")
    delivery.settle()
    later = exchange.send("speak", "n")

    assert later.error is None
    assert later.warning is not None
    assert "notify" in later.warning
    assert "vox.local.md unreadable" in later.warning
    assert exchange.send("speak", "y").warning is None


def test_a_vibe_chosen_in_parts_during_an_outage_lands_in_order() -> None:
    sender = _GatedSender()
    retry = SettingsDelivery(
        lambda: sender, lambda: None, patient=True, pause=_Pauses()
    )
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send_vibe(VibeChange(mode="auto"))
    exchange.send_vibe(VibeChange(mood="calm"))
    sender.up = True
    retry.settle()

    assert [r.vibe for r in sender.landed] == [
        VibeChange(mode="auto"),
        VibeChange(mood="calm"),
    ]


def test_a_change_sent_after_the_outage_lands_behind_the_held_ones() -> None:
    """A held "auto" clears the mood, so it must not land after a newer mood."""

    class _Never:
        """A worker's pause that never returns while the test runs."""

        def __call__(self, seconds: float) -> None:
            del seconds
            released.wait(timeout=10)

    released = threading.Event()
    sender = _GatedSender()
    retry = SettingsDelivery(lambda: sender, lambda: None, patient=True, pause=_Never())
    exchange = SettingsExchange(lambda: _ROOT, retry)

    exchange.send_vibe(VibeChange(mode="auto"))
    sender.up = True
    reply = exchange.send_vibe(VibeChange(mood="calm"))
    released.set()
    retry.settle()

    assert reply == SettingsReply()
    assert [r.vibe for r in sender.landed][-1] == VibeChange(mood="calm")
    assert VibeChange(mode="auto") in [r.vibe for r in sender.landed]

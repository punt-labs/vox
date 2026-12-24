"""Retry diagnostics summarize a whole outage instead of logging every tick."""

import asyncio
import logging

import pytest
from punt_lux.client.rest_transport import HubUnavailableError

from punt_vox.core.lux_common import HubOutageLog
from punt_vox.daemon.music_player.lux_receive_retry import LuxReceiveRetry


async def test_fault_resume_and_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    retry = LuxReceiveRetry(HubOutageLog(logging.getLogger(__name__)))
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)

    async def listen() -> None:
        if len(delays) == 1100:
            retry.connected()
        if len(delays) < 1101:
            raise HubUnavailableError("offline")
        retry.connected()

    monkeypatch.setattr(asyncio, "sleep", sleep)
    await retry.run(listen, 5)
    assert delays == [5, 10, 20] + [30] * 1097 + [5]


@pytest.mark.parametrize("error", [HubUnavailableError, ValueError])
async def test_outage_has_one_warning_and_one_recovery(
    caplog: pytest.LogCaptureFixture, error: type[Exception]
) -> None:
    retry = LuxReceiveRetry(HubOutageLog(logging.getLogger(__name__)))
    attempts = 0

    async def listen() -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise error("private-failure-value")
        retry.connected()

    with caplog.at_level(logging.DEBUG):
        await retry.run(listen, 0)
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    summaries = [r for r in caplog.records if "outcome=" in r.getMessage()]
    assert len(warnings) == 1
    assert len(summaries) == 1
    assert summaries[0].getMessage().endswith("outcome=recovered failures=3")
    assert summaries[0].levelno == logging.INFO
    assert (
        sum(
            r.levelno == logging.DEBUG and "failed; retrying" in r.getMessage()
            for r in caplog.records
        )
        == 2
    )
    assert "private-failure-value" not in caplog.text


async def test_clean_handshake_log_says_menu_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Check only that the handshake log line names the menu and no install.

    The no-install guarantee itself is tested by
    ``test_closed_window.py::test_a_hub_reconnect_installs_nothing`` and
    ``test_lux_subscription.py::test_on_connect_never_shows_the_window``.
    """
    retry = LuxReceiveRetry(HubOutageLog(logging.getLogger(__name__)))

    async def listen() -> None:
        retry.connected()

    with caplog.at_level(logging.INFO):
        await retry.run(listen, 0)
    [handshake] = [
        r.getMessage() for r in caplog.records if "handshake" in r.getMessage()
    ]
    assert "re-registering the menu" in handshake
    assert "installing" not in handshake

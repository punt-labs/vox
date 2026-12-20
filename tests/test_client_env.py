"""Tests for :class:`punt_vox.client.env.DaemonEnv`, the ``VOXD_*`` overrides."""

from __future__ import annotations

import pytest

from punt_vox.client.env import DaemonEnv


def test_empty_environment_gives_the_loopback_host() -> None:
    assert DaemonEnv({}).host() == "127.0.0.1"


def test_blank_host_is_no_override() -> None:
    assert not DaemonEnv({"VOXD_HOST": "  "}).names_host()


def test_named_host_is_stripped() -> None:
    assert DaemonEnv({"VOXD_HOST": " box.lan "}).host() == "box.lan"


def test_named_host_names_the_daemon_host() -> None:
    assert DaemonEnv({"VOXD_HOST": "box.lan"}).names_host()


def test_unset_port_is_no_override() -> None:
    assert DaemonEnv({}).port() is None


def test_port_parses_a_decimal_port() -> None:
    assert DaemonEnv({"VOXD_PORT": " 8421 "}).port() == 8421


@pytest.mark.parametrize("raw", ["0", "65536", "abc", "-1"])
def test_bad_port_raises_naming_the_variable(raw: str) -> None:
    with pytest.raises(ValueError, match=r"^VOXD_PORT="):
        DaemonEnv({"VOXD_PORT": raw}).port()


def test_unset_token_falls_back() -> None:
    assert DaemonEnv({"VOXD_TOKEN": ""}).token() is None


def test_token_is_stripped() -> None:
    assert DaemonEnv({"VOXD_TOKEN": " tok \n"}).token() == "tok"


def test_read_takes_the_process_environment_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VOXD_HOST", "first")
    before = DaemonEnv.read()
    monkeypatch.setenv("VOXD_HOST", "second")
    assert (before.host(), DaemonEnv.read().host()) == ("first", "second")

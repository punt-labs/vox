"""Tests for :mod:`punt_vox.daemon.process_env`."""

from __future__ import annotations

from punt_vox.daemon.process_env import child_environment

_PARENT = {
    "PATH": "/usr/bin",
    "HOME": "/home/u",
    "LC_ALL": "C.UTF-8",
    "XDG_RUNTIME_DIR": "/run/user/1000",
    "ANTHROPIC_API_KEY": "secret",
    "OPENAI_API_KEY": "other-secret",
}


def test_only_the_base_variables_pass() -> None:
    assert child_environment(_PARENT) == {
        "PATH": "/usr/bin",
        "HOME": "/home/u",
        "LC_ALL": "C.UTF-8",
        "XDG_RUNTIME_DIR": "/run/user/1000",
    }


def test_named_extras_pass_and_nothing_else_does() -> None:
    admitted = child_environment(_PARENT, also=frozenset({"ANTHROPIC_API_KEY"}))

    assert admitted["ANTHROPIC_API_KEY"] == "secret"
    assert "OPENAI_API_KEY" not in admitted


def test_a_prefix_must_lead_the_name() -> None:
    assert child_environment({"MY_LC_X": "1", "NOT_XDG_Y": "2"}) == {}

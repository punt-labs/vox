"""Tests for ConfigUnreadableError: the refusal that names the file and the cause."""

from __future__ import annotations

import errno

import pytest

from punt_vox.core.config_unreadable_error import ConfigUnreadableError


def _refusal() -> ConfigUnreadableError:
    return ConfigUnreadableError(errno.EACCES, "Permission denied", "/repo/vox.md")


def test_the_summary_is_the_file_then_the_cause() -> None:
    assert _refusal().summary == "/repo/vox.md: Permission denied"


def test_any_handler_that_prints_it_names_the_file() -> None:
    assert str(_refusal()) == "/repo/vox.md: Permission denied"


def test_it_is_an_oserror_carrying_the_errno() -> None:
    assert _refusal().errno == errno.EACCES


def test_it_can_be_caught_as_the_oserror_the_writer_raises() -> None:
    with pytest.raises(OSError, match="no closing"):
        raise ConfigUnreadableError(errno.EBADMSG, "no closing ---", "/repo/vox.md")

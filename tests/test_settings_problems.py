"""Tests for SettingsProblems: what a lenient read reports it passed over."""

from __future__ import annotations

import errno
from pathlib import Path

from punt_vox.core.config_text import ConfigEncodingError
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.settings_problems import SettingsProblems


def _unreadable(name: str) -> ConfigUnreadableError:
    return ConfigUnreadableError(errno.EACCES, "Permission denied", name)


def test_nothing_is_reported_before_anything_is_noted() -> None:
    assert SettingsProblems().reason is None


def test_an_unreadable_file_is_reported_as_file_then_cause() -> None:
    problems = SettingsProblems()

    problems.note(_unreadable("/repo/vox.md"))

    assert problems.reason == "/repo/vox.md: Permission denied"


def test_a_non_utf8_file_is_reported_by_name_not_by_the_codecs_bytes() -> None:
    problems = SettingsProblems()
    path = Path("/repo/vox.md")
    codec = UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid continuation byte")

    problems.note(ConfigEncodingError(path, codec))

    assert problems.reason == "/repo/vox.md is not valid UTF-8"


def test_the_first_problem_is_kept() -> None:
    problems = SettingsProblems()

    problems.note(_unreadable("/first/vox.md"))
    problems.note(_unreadable("/second/vox.local.md"))

    assert problems.reason == "/first/vox.md: Permission denied"


def test_a_plain_oserror_is_reported_by_its_text() -> None:
    problems = SettingsProblems()

    problems.note(OSError(errno.EIO, "Input/output error"))

    assert problems.reason is not None
    assert "Input/output error" in problems.reason

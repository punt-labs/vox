"""Tests for punt_vox.core.config_writer -- guarded config writes and how they end."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.config import ConfigStore
from punt_vox.core.config_writer import Written
from punt_vox.core.seed_notices import SeedNotices

if TYPE_CHECKING:
    from collections.abc import Callable


def _write(finder: Callable[[], Path], updates: dict[str, str]) -> Written:
    """Attempt one write in the directory *finder* resolves at write time."""
    return Written.attempted(lambda: ConfigStore(finder()).write_fields(updates))


def test_a_write_that_lands_has_no_error_and_no_notices(tmp_path: Path) -> None:
    written = _write(lambda: tmp_path, {"notify": "c"})
    assert written == Written(error=None)
    assert ConfigStore(tmp_path).read_field("notify") == "c"


def test_a_notice_raised_while_resolving_the_directory_is_kept(
    tmp_path: Path,
) -> None:
    def finder() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    written = _write(finder, {"notify": "c"})

    assert written.error is None
    assert written.notices == ("vox.local.md left trackable: git said why",)


@pytest.mark.parametrize(
    "fault",
    [TimeoutError("another vox/punt process is writing x; retry"), ValueError("bad")],
)
def test_a_fault_while_resolving_the_directory_is_an_error(
    fault: Exception,
) -> None:
    def finder() -> Path:
        raise fault

    written = _write(finder, {"notify": "c"})

    assert written.error == str(fault)


def test_a_notice_raised_before_the_write_failed_is_kept_with_the_error(
    tmp_path: Path,
) -> None:
    """A warning is not lost because the write it came with was rejected."""

    def finder() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    written = _write(finder, {"vibe": "two\nlines"})

    assert written.error is not None
    assert written.notices == ("vox.local.md left trackable: git said why",)


def test_a_value_the_caller_sent_is_refused_without_a_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="punt_vox.core.config_writer"):
        written = _write(lambda: tmp_path, {"vibe": 'say "hi"'})
    assert written.error is not None
    (record,) = caplog.records
    assert record.levelno < logging.ERROR
    assert record.exc_info is None


def test_a_filesystem_fault_is_logged_with_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def finder() -> Path:
        raise PermissionError(13, "Permission denied", "/repo/.punt-labs/vox")

    with caplog.at_level(logging.DEBUG, logger="punt_vox.core.config_writer"):
        _write(finder, {"notify": "c"})
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None


def test_any_other_value_error_inside_the_write_keeps_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only a value the caller sent is a refusal; the rest are faults to trace."""

    def finder() -> Path:
        raise ValueError("an index was out of range")

    with caplog.at_level(logging.DEBUG, logger="punt_vox.core.config_writer"):
        written = _write(finder, {"notify": "c"})
    assert written.error == "an index was out of range"
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None
    assert "refused" not in record.getMessage()


def test_a_config_file_that_is_not_utf8_is_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "vox.local.md").write_bytes(b"---\nvibe: caf\xe9\n---\n")
    with caplog.at_level(logging.DEBUG, logger="punt_vox.core.config_writer"):
        written = _write(lambda: tmp_path, {"vibe": "calm"})
    assert written.error is not None
    assert str(tmp_path / "vox.local.md") in written.error
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert "refused" not in record.getMessage()

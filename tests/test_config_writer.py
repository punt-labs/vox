"""Tests for punt_vox.config_writer -- guarded config writes and their replies."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from punt_vox.config import ConfigStore
from punt_vox.config_writer import ConfigWriter, Written
from punt_vox.seed_notices import SeedNotices


def test_a_write_that_lands_has_no_error_and_no_notices(tmp_path: Path) -> None:
    written = ConfigWriter(lambda: tmp_path).write_fields({"notify": "c"})
    assert written == Written(error=None)
    assert ConfigStore(tmp_path).read_field("notify") == "c"
    assert json.loads(written.reply({"notify": "c"})) == {"notify": "c"}


def test_a_notice_raised_while_resolving_the_directory_rides_the_reply(
    tmp_path: Path,
) -> None:
    def finder() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    written = ConfigWriter(finder).write_fields({"notify": "c"})

    assert written.error is None
    assert json.loads(written.reply({"notify": "c"})) == {
        "notify": "c",
        "warning": "vox.local.md left trackable: git said why",
    }


@pytest.mark.parametrize(
    "fault",
    [TimeoutError("another vox/punt process is writing x; retry"), ValueError("bad")],
)
def test_a_fault_while_resolving_the_directory_is_an_error_envelope(
    fault: Exception,
) -> None:
    def finder() -> Path:
        raise fault

    written = ConfigWriter(finder).write_fields({"notify": "c"})

    assert written.error is not None
    assert json.loads(written.error) == {"error": str(fault)}

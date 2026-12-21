from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from test_workers import FakeWorkerProvider, TrivialProfile, _registry

from punt_vox.daemon.workers.cleanup import WorkerCleanup
from punt_vox.daemon.workers.start_request import WorkerStart

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.workers.contracts import HarnessProfile


def test_failed_cleanup_keeps_result_and_is_retryable(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    record = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    profiles: dict[str, HarnessProfile] = {"test": TrivialProfile()}
    retired = record.retire()

    with patch.object(TrivialProfile, "cleanup", side_effect=OSError("busy")):
        failed = WorkerCleanup(retired).run(profiles)
    assert WorkerCleanup(failed).pending()
    assert failed.last_report == {**retired.last_report, "cleanup_error": "OSError"}

    cleaned = WorkerCleanup(failed).run(profiles)
    assert cleaned.state == "exited"
    assert cleaned.last_report == {**record.last_report, "pane_stop_pending": True}
    assert not WorkerCleanup(cleaned).pending()

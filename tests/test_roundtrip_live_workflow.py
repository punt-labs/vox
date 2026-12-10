"""Lint ``.github/workflows/roundtrip-live.yml`` for bounded, diagnosable runs.

The workflow runs against GitHub-hosted runners whose Ubuntu mirrors stall
without failing. An unbounded ``apt-get`` then holds the job until its
``timeout-minutes`` cap and leaves no diagnostics, so each ``apt-get`` call is
wrapped in ``timeout`` as ``test.yml`` does.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_WORKFLOW = (
    Path(__file__).resolve().parent.parent
    / ".github"
    / "workflows"
    / "roundtrip-live.yml"
)

# An apt-get invocation, not a mention of the word in a comment.
_APT_CALL = re.compile(r"^\s*(?:-\s+run:\s*)?(?:sudo\s+)?(?P<command>.*\bapt-get\b.*)$")
_BOUNDED = re.compile(r"\btimeout\s+-k\s+\d+\s+\d+\s+apt-get\b")


def _apt_lines() -> list[str]:
    lines = []
    for line in _WORKFLOW.read_text().splitlines():
        if line.lstrip().startswith("#"):
            continue
        if _APT_CALL.match(line):
            lines.append(line)
    return lines


def test_workflow_installs_packages_with_apt() -> None:
    """Guard the lint below against matching nothing."""
    assert len(_apt_lines()) == 6  # update + install in each of three steps


def test_every_apt_get_call_is_wrapped_in_timeout() -> None:
    unbounded = [line.strip() for line in _apt_lines() if not _BOUNDED.search(line)]
    assert unbounded == []


def test_apt_update_fails_on_any_index_error() -> None:
    updates = [line for line in _apt_lines() if "apt-get update" in line]
    assert len(updates) == 3
    assert all("--error-on=any" in line for line in updates)


def _playback_steps() -> list[dict[str, object]]:
    workflow = yaml.safe_load(_WORKFLOW.read_text())
    steps: list[dict[str, object]] = workflow["jobs"]["playback-capture"]["steps"]
    return steps


def test_playback_capture_uploads_voxd_log_on_failure() -> None:
    uploads = [
        step
        for step in _playback_steps()
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    assert len(uploads) == 1
    upload = uploads[0]
    assert "failure()" in str(upload["if"])
    config = upload["with"]
    assert isinstance(config, dict)
    # voxd logs under HOME/.punt-labs/vox/logs, a hidden directory.
    assert "/.punt-labs/vox/logs/" in str(config["path"])
    assert config["include-hidden-files"] is True
    assert config["if-no-files-found"] == "warn"
    # The child stdout/stderr files running() writes next to the daemon's HOME.
    for root in ("playback", "playback-polly"):
        assert f"runner.temp }}}}/{root}/**/audio/*.log" in str(config["path"])


def test_playback_pytest_runs_put_basetemp_where_the_upload_looks() -> None:
    runs = [
        str(step["run"])
        for step in _playback_steps()
        if "test_playback_capture.py" in str(step.get("run", ""))
    ]
    assert len(runs) == 2
    upload = next(
        str(step["with"])
        for step in _playback_steps()
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    )
    for run in runs:
        match = re.search(r'--basetemp="\$RUNNER_TEMP/(playback[\w-]*)"', run)
        assert match, run
        assert f"runner.temp }}}}/{match.group(1)}/" in upload

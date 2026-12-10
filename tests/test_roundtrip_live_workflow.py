"""Lint ``.github/workflows/roundtrip-live.yml`` for bounded, diagnosable runs.

The workflow runs against GitHub-hosted runners whose Ubuntu mirrors stall
without failing. An unbounded ``apt-get`` then holds the job until its
``timeout-minutes`` cap and leaves no diagnostics, so each ``apt-get`` call is
wrapped in ``timeout`` as ``test.yml`` does.
"""

from __future__ import annotations

import re
from pathlib import Path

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

"""Tests for :mod:`punt_vox.daemon.workers.start_request`."""

from __future__ import annotations

from dataclasses import replace

from punt_vox.daemon.workers.start_request import WorkerStart


def test_provider_and_harness_default_to_tmux_and_claude() -> None:
    request = WorkerStart("fix it", "/repo")
    assert (request.provider, request.harness) == ("tmux", "claude")


def test_a_changed_request_is_a_new_value_and_the_original_is_kept() -> None:
    request = WorkerStart("fix it", "/repo")
    other = replace(request, task="other")
    assert (request.task, other.task) == ("fix it", "other")
    assert hash(request) == hash(WorkerStart("fix it", "/repo"))

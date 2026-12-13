"""The work meter counts instructions and always hands its tool id back."""

from __future__ import annotations

import sys

import pytest

from .work_meter import WorkMeter


def _count_to(limit: int) -> int:
    total = 0
    for step in range(limit):
        total += step
    return total


def test_the_same_work_counts_the_same_instructions() -> None:
    def work() -> object:
        return _count_to(100)

    assert WorkMeter.measure(work) == WorkMeter.measure(work)


def test_more_work_counts_more_instructions() -> None:
    assert WorkMeter.measure(lambda: _count_to(1000)) > WorkMeter.measure(
        lambda: _count_to(10)
    )


def test_a_failure_inside_the_block_frees_the_tool_id() -> None:
    with pytest.raises(ValueError, match="inside"), WorkMeter():
        raise ValueError("inside")
    WorkMeter.measure(lambda: None)  # Would raise if the id were still held.


def test_a_failure_while_starting_frees_the_tool_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(tool_id: int, event_set: int) -> None:
        raise RuntimeError("refused")

    with monkeypatch.context() as patch:
        patch.setattr(sys.monitoring, "set_events", refuse)
        with pytest.raises(RuntimeError, match="refused"):
            WorkMeter().__enter__()
    WorkMeter.measure(lambda: None)  # Would raise if the id were still held.


def test_a_tool_id_held_by_a_profiler_is_left_alone() -> None:
    monitoring = sys.monitoring
    monitoring.use_tool_id(monitoring.PROFILER_ID, "a-profiler")
    try:
        assert WorkMeter.measure(lambda: _count_to(10)) > 0
        assert monitoring.get_tool(monitoring.PROFILER_ID) == "a-profiler"
    finally:
        monitoring.free_tool_id(monitoring.PROFILER_ID)


def test_all_tool_ids_taken_names_the_conflict() -> None:
    monitoring = sys.monitoring
    free = [tool for tool in range(6) if monitoring.get_tool(tool) is None]
    for tool in free:
        monitoring.use_tool_id(tool, "squatter")
    try:
        with pytest.raises(RuntimeError, match="squatter"):
            WorkMeter().__enter__()
    finally:
        for tool in free:
            monitoring.free_tool_id(tool)

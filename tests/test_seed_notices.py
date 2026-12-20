"""Tests for punt_vox.core.seed_notices -- reasons handed to whoever asked for them."""

from __future__ import annotations

from punt_vox.core.seed_notices import SeedNotices


def test_a_report_reaches_the_caller_that_is_collecting() -> None:
    with SeedNotices.collected() as notices:
        SeedNotices.report("vox.local.md left trackable: reason")
    assert notices == ["vox.local.md left trackable: reason"]


def test_a_report_with_nobody_collecting_goes_nowhere() -> None:
    SeedNotices.report("nobody asked")
    with SeedNotices.collected() as notices:
        pass
    assert notices == []


def test_an_inner_collector_keeps_its_reports_from_the_outer_one() -> None:
    with SeedNotices.collected() as outer:
        SeedNotices.report("first")
        with SeedNotices.collected() as inner:
            SeedNotices.report("second")
        SeedNotices.report("third")
    assert inner == ["second"]
    assert outer == ["first", "third"]

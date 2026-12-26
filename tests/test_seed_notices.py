"""Tests for punt_vox.core.seed_notices -- reasons handed to whoever asked for them."""

from __future__ import annotations

from punt_vox.core.seed_notices import collected_notices, report_notice


def test_a_report_reaches_the_caller_that_is_collecting() -> None:
    with collected_notices() as notices:
        report_notice("vox.local.md left trackable: reason")
    assert notices == ["vox.local.md left trackable: reason"]


def test_a_report_with_nobody_collecting_goes_nowhere() -> None:
    report_notice("nobody asked")
    with collected_notices() as notices:
        pass
    assert notices == []


def test_an_inner_collector_keeps_its_reports_from_the_outer_one() -> None:
    with collected_notices() as outer:
        report_notice("first")
        with collected_notices() as inner:
            report_notice("second")
        report_notice("third")
    assert inner == ["second"]
    assert outer == ["first", "third"]

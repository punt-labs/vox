"""Tests for punt_vox.core.types.mic -- the microphone probe report wire value."""

from __future__ import annotations

import dataclasses

import pytest

from punt_vox.core.types.capture import CaptureWindow
from punt_vox.core.types.mic import MicProbeReport


def _report(
    *,
    peak: int = 5,
    samples: int = 10,
    overflows: int = 0,
    platform: str = "linux",
    device: str = "mic",
) -> MicProbeReport:
    return MicProbeReport(
        device=device,
        platform=platform,
        window=CaptureWindow(
            sample_rate_hz=16_000, peak=peak, samples=samples, overflows=overflows
        ),
    )


def test_report_round_trips_through_the_wire() -> None:
    report = _report(
        device="MacBook Pro Microphone",
        peak=812,
        samples=16_000,
        overflows=2,
        platform="darwin",
    )
    assert MicProbeReport.from_wire(report.to_wire()) == report
    assert report.window.signal
    assert report.to_wire()["overflows"] == 2
    assert report.to_wire()["platform"] == "darwin"
    assert report.platform == "darwin"


def test_wire_mapping_stays_flat() -> None:
    """The window is a client-side grouping; the frame keeps six flat fields."""
    assert _report(peak=812, samples=16_000, overflows=2).to_wire() == {
        "device": "mic",
        "sample_rate_hz": 16_000,
        "peak": 812,
        "samples": 16_000,
        "overflows": 2,
        "platform": "linux",
    }


def test_from_wire_rejects_a_reply_without_the_daemon_platform() -> None:
    wire = _report(peak=0, samples=16_000).to_wire()
    del wire["platform"]
    with pytest.raises(ValueError, match="missing a report field"):
        MicProbeReport.from_wire(wire)


def test_from_wire_rejects_a_reply_without_the_overflow_count() -> None:
    wire = _report(peak=0, samples=16_000).to_wire()
    del wire["overflows"]
    with pytest.raises(ValueError, match="missing a report field"):
        MicProbeReport.from_wire(wire)


def test_from_wire_rejects_a_non_mapping_reply() -> None:
    with pytest.raises(ValueError, match="mic probe reply"):
        MicProbeReport.from_wire(["not", "a", "mapping"])


def test_report_fields_are_read_only() -> None:
    """The report is the daemon's evidence; a caller reads it and cannot edit it."""
    report = _report()
    window = report.window
    assert (report.device, window.sample_rate_hz) == ("mic", 16_000)
    assert (window.peak, window.samples, window.overflows) == (5, 10, 0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.window = window  # type: ignore[misc]  # the assignment is the test
    with pytest.raises(dataclasses.FrozenInstanceError):
        window.peak = 0  # type: ignore[misc]  # the assignment is the test
    assert not hasattr(report, "__dict__")
    assert not hasattr(window, "__dict__")


def test_equal_reports_hash_alike_and_repr_as_their_constructor() -> None:
    report = _report(overflows=1)
    same = _report(overflows=1)
    assert report == same
    assert hash(report) == hash(same)
    assert report != _report(overflows=1, platform="darwin")
    assert report != _report(overflows=2)
    foreign: object = "mic"
    assert report != foreign
    assert repr(report) == (
        "MicProbeReport(device='mic', platform='linux',"
        " window=CaptureWindow(sample_rate_hz=16000, peak=5, samples=10,"
        " overflows=1))"
    )


@pytest.mark.parametrize("field", ["sample_rate_hz", "peak", "samples", "overflows"])
def test_from_wire_rejects_a_boolean_in_a_numeric_field(field: str) -> None:
    """JSON booleans are ints to isinstance; a reply carrying one is malformed."""
    wire = _report(peak=812, samples=16_000, platform="darwin").to_wire()
    wire[field] = True
    with pytest.raises(ValueError, match=field):
        MicProbeReport.from_wire(wire)

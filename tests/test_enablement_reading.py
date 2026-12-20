"""Tests for ``EnablementReading`` -- what the guide check reads of enablement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.enablement_status import EffectiveEnablement

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.setup.enablement_reading import EnablementReading


def test_the_resolved_state_satisfies_the_reading(tmp_path: Path) -> None:
    """The type checker holds the conformance; the values come through intact."""
    reading: EnablementReading = EnablementState.resolve(tmp_path)
    assert isinstance(reading, EffectiveEnablement)
    assert (reading.on, reading.status, reading.deciding_file) == (
        False,
        "absent",
        None,
    )
    assert reading.shared_guide_loads is False

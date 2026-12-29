"""What the user sees of the panel while Lux refuses, restarts or is away."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from panel.lux_window import REFUSED, Panel
from punt_vox.panel.radio_control import MIC_MODE_SPEC, NOTIFY_SPEC

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
async def panel(tmp_path: Path) -> Panel:
    """Return a panel the user has opened."""
    opened = Panel(tmp_path)
    await opened.click_menu()
    opened.lux.calls.clear()
    return opened


class TestLuxRefuses:
    """Lux says no to a scene; whether the window is still there is in the code."""

    async def test_a_refused_change_leaves_the_panel_following_later_ones(
        self, panel: Panel
    ) -> None:
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.refusal = None

        panel.store.write_fields({"speak": "n"})
        await panel.runner.reconciled()

        assert (panel.value(NOTIFY_SPEC), panel.value(MIC_MODE_SPEC)) == (2, 0)
        assert "show" in panel.lux.calls  # the scene lux refused goes out whole

    async def test_the_settings_check_goes_on_after_a_refusal(
        self, panel: Panel
    ) -> None:
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.refusal = None

        panel.store.write_fields({"notify": "y"})
        await panel.runner.reconciled()

        assert panel.value(NOTIFY_SPEC) == 1

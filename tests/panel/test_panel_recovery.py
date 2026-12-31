"""What the user sees of the panel while Lux refuses, restarts or is away."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import pytest
from punt_lux.client.rest_transport import HubUnavailableError
from test_lux_common.manual_clock import ManualClock, settle

from panel.lux_window import PROVIDER, REFUSED, Panel
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.radio_control import NOTIFY_SPEC, SPEAK_SPEC

if TYPE_CHECKING:
    from pathlib import Path

    from punt_lux.wire.operations import RenderRequest


@pytest.fixture
async def clock(monkeypatch: pytest.MonkeyPatch) -> ManualClock:
    """Return the clock every retry of the test waits on."""
    return ManualClock(monkeypatch)


@pytest.fixture
async def panel(tmp_path: Path, clock: ManualClock) -> Panel:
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

        assert (panel.value(NOTIFY_SPEC), panel.value(SPEAK_SPEC)) == (2, 0)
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


class TestAWindowLuxLost:
    """Lux restarted, and only the user's menu click opens the panel again."""

    async def test_a_change_of_provider_does_not_open_the_panel(
        self, panel: Panel
    ) -> None:
        panel.lux.restart()
        await panel.switch_provider()
        assert (panel.lux.window, panel.lux.calls) == ({}, ["update"])

    async def test_a_correction_does_not_open_the_panel(self, panel: Panel) -> None:
        panel.voxd.refuses = True
        panel.lux.restart()
        await panel.pick(NOTIFY_SPEC, 2)
        assert (panel.lux.window, panel.lux.calls) == ({}, ["update"])

    async def test_a_scene_lux_refused_before_does_not_open_the_panel(
        self, panel: Panel
    ) -> None:
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.refusal = None
        panel.lux.restart()

        await panel.pick(NOTIFY_SPEC, 0)

        assert panel.lux.window == {}

    async def test_the_menu_opens_it_with_the_current_settings(
        self, panel: Panel
    ) -> None:
        panel.lux.restart()
        await panel.switch_provider()
        await panel.click_menu()
        assert panel.lux.value(PROVIDER) == PROVIDER_NAMES.index("openai") + 1


class TestAWindowThatIsThere:
    """A whole scene still reaches an open panel without a click."""

    async def test_a_change_of_provider_is_shown(self, panel: Panel) -> None:
        await panel.switch_provider()
        assert panel.lux.value(PROVIDER) == PROVIDER_NAMES.index("openai") + 1

    async def test_a_control_voxd_refused_goes_back(self, panel: Panel) -> None:
        panel.voxd.refuses = True
        await panel.pick(NOTIFY_SPEC, 2)
        assert panel.value(NOTIFY_SPEC) == 1


class TestLuxWasAway:
    """What Lux missed reaches the panel without a further change or click."""

    async def test_a_lost_change_is_sent_when_lux_is_back(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        panel.store.write_fields({"notify": "c"})
        await panel.runner.reconciled()
        panel.lux.is_down = False

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle

    async def test_a_lost_correction_is_sent_when_lux_is_back(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.voxd.refuses = True
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        assert panel.value(NOTIFY_SPEC) == 2  # lux moved the control by itself
        panel.lux.is_down = False

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 1

    @pytest.mark.parametrize("refuses", [False, True], ids=["change", "correction"])
    async def test_a_push_that_found_no_luxd_at_all_is_sent_later(
        self, panel: Panel, clock: ManualClock, refuses: bool
    ) -> None:
        panel.voxd.refuses = refuses
        panel.has_port = False
        await panel.pick(NOTIFY_SPEC, 2)
        panel.has_port = True

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == (1 if refuses else 2)
        assert "show" in panel.lux.calls  # nothing less puts a control back

    async def test_a_control_changed_back_elsewhere_while_lux_was_away_is_put_right(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        # The settings end where lux last confirmed them; the control does not.
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.store.write_fields({"notify": "y"})
        await panel.runner.reconciled()
        panel.lux.is_down = False

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 1

    async def test_the_retry_sends_the_settings_of_its_own_moment(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        await panel.pick(SPEAK_SPEC, 0)
        await panel.pick(NOTIFY_SPEC, 0)
        panel.lux.is_down = False

        await clock.advance(60)

        assert (panel.value(NOTIFY_SPEC), panel.value(SPEAK_SPEC)) == (0, 0)
        assert panel.lux.calls.count("show") == 1

    async def test_the_retries_never_stop_and_wait_at_most_the_cap(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)

        await clock.advance(24 * 60 * 60)

        assert clock.delays[:7] == [1, 2, 4, 8, 16, 30, 30]
        assert set(clock.delays[6:]) == {30}
        assert len(clock.delays) > 2000

    async def test_the_connection_coming_back_sends_it_at_once(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False

        panel.lux.pick(NOTIFY_SPEC.element_id, 1)
        panel.guard.connected()
        await settle()

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle

    async def test_a_refused_scene_goes_out_again_until_lux_takes_it(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.voxd.refuses = True
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        await clock.advance(120)
        assert panel.value(NOTIFY_SPEC) == 2
        panel.lux.refusal = None

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 1
        assert clock.is_idle

    async def test_a_retry_does_not_open_a_window_lux_lost(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.voxd.refuses = True
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        panel.lux.restart()

        await clock.advance(60)

        assert panel.lux.window == {}
        assert "show" not in panel.lux.calls
        assert clock.is_idle

    async def test_a_lost_menu_click_does_not_open_the_panel_later(
        self, tmp_path: Path, clock: ManualClock
    ) -> None:
        panel = Panel(tmp_path)
        panel.lux.is_down = True
        await panel.click_menu()
        panel.lux.is_down = False
        await clock.advance(60)
        # One question whether lux has the window; it has not, and that is the end.
        assert (panel.lux.window, panel.lux.calls) == ({}, ["show", "update"])
        assert (clock.delays, clock.is_idle) == ([1], True)

    async def test_a_panel_lux_opened_without_answering_follows_the_settings(
        self, tmp_path: Path, clock: ManualClock
    ) -> None:
        panel = Panel(tmp_path)
        panel.lux.stalls = True
        await panel.click_menu()
        panel.lux.stalls = False
        panel.store.write_fields({"notify": "c"})
        await panel.runner.reconciled()

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle

    async def test_a_fault_before_the_push_does_not_end_the_retries(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        panel.lux.pick(NOTIFY_SPEC.element_id, 1)
        panel.faults.append(RuntimeError("no client"))

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle

    async def test_a_click_whose_second_half_cannot_be_drawn_catches_up(
        self, panel: Panel, clock: ManualClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        panel.store.write_fields({"notify": "c"})
        drawn = PanelScene.render_request
        faults = [RuntimeError("no drawing"), None]

        def draw(scene: PanelScene) -> RenderRequest:
            if faults and (fault := faults.pop()) is not None:
                raise fault
            return drawn(scene)

        monkeypatch.setattr(PanelScene, "render_request", draw)
        await panel.click_menu()
        assert panel.value(NOTIFY_SPEC) == 1

        await clock.advance(60)

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle


class TestTheConnectionReturns:
    """The settings read on connect is shown on an open panel, and opens none."""

    @staticmethod
    async def _reconnect(panel: Panel) -> None:
        """Do what the leg does on a handshake, ahead of the next settings check."""
        panel.guard.connected()
        await panel.runner.warmed()

    async def test_a_change_the_read_finds_first_reaches_an_open_panel(
        self, panel: Panel
    ) -> None:
        panel.store.write_fields({"notify": "c"})
        await self._reconnect(panel)
        await panel.runner.reconciled()
        assert panel.value(NOTIFY_SPEC) == 2

    async def test_a_refused_read_is_said_on_an_open_panel(self, panel: Panel) -> None:
        panel.voxd.refuses_reads = True
        await self._reconnect(panel)
        assert "not now" in str(panel.lux.window)

    @pytest.mark.parametrize("refuses", [False, True], ids=["read", "refused"])
    async def test_a_closed_panel_is_sent_nothing(
        self, tmp_path: Path, clock: ManualClock, refuses: bool
    ) -> None:
        panel = Panel(tmp_path)
        panel.voxd.refuses_reads = refuses
        await self._reconnect(panel)
        await clock.advance(60)
        assert (panel.lux.window, panel.lux.calls) == ({}, [])


class TestTheLog:
    """What the log says of a panel that is out of date."""

    async def test_a_refused_click_is_a_warning_after_the_same_refusal(
        self, panel: Panel, clock: ManualClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        await panel.click_close()
        caplog.clear()
        await panel.click_menu()
        said = [r.levelno for r in caplog.records if "bad field" in r.message]
        assert said == [logging.WARNING]
        assert clock.is_idle

    async def test_an_outage_after_a_close_lux_answered_is_a_new_one(
        self, panel: Panel, clock: ManualClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        await panel.click_close()
        assert clock.is_idle
        caplog.clear()

        panel.lux.is_down = True
        await panel.click_menu()

        said = [r.levelno for r in caplog.records if "luxd unavailable" in r.message]
        assert said == [logging.WARNING]

    @pytest.mark.parametrize("lost", ["is_down", "has_port"])
    async def test_each_click_in_an_outage_is_a_warning_and_the_retries_are_quiet(
        self,
        panel: Panel,
        clock: ManualClock,
        caplog: pytest.LogCaptureFixture,
        lost: str,
    ) -> None:
        caplog.set_level(logging.DEBUG)

        def warnings() -> int:
            said = [r for r in caplog.records if "luxd unavailable" in r.message]
            return sum(r.levelno == logging.WARNING for r in said)

        panel.lux.is_down = lost == "is_down"
        panel.has_port = lost != "has_port"
        await panel.pick(NOTIFY_SPEC, 2)
        assert warnings() == 1

        await panel.click_menu()
        await panel.click_menu()
        assert warnings() == 3

        await clock.advance(3600)
        assert warnings() == 3

    async def test_a_refused_first_click_is_said_to_leave_the_panel_closed(
        self, tmp_path: Path, clock: ManualClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        panel = Panel(tmp_path)
        panel.lux.refusal = REFUSED
        await panel.click_menu()
        [record] = [r for r in caplog.records if "rejected: bad field" in r.message]
        assert "the panel stays closed until the next click" in record.message
        assert clock.is_idle

    async def test_a_refusal_of_an_open_panel_is_said_to_be_followed_up(
        self, panel: Panel, caplog: pytest.LogCaptureFixture
    ) -> None:
        panel.lux.refusal = REFUSED
        await panel.pick(NOTIFY_SPEC, 2)
        [record] = [r for r in caplog.records if "rejected: bad field" in r.message]
        assert "sending it whole later" in record.message

    async def test_a_fault_that_stays_is_an_error_once(
        self, panel: Panel, clock: ManualClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        panel.lux.breaks = ValueError("bad reply")
        await panel.pick(NOTIFY_SPEC, 2)
        caplog.clear()
        await clock.advance(3600)
        said = [r.levelno for r in caplog.records if "sent again" in r.message]
        assert said[0] == logging.ERROR
        assert len(said) > 100
        assert set(said[1:]) == {logging.DEBUG}

    async def test_another_fault_and_one_after_a_success_are_errors(
        self, panel: Panel, clock: ManualClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.ERROR)
        faults = ("bad reply", "worse reply", None, "worse reply")
        for choice, fault in enumerate(faults):
            panel.lux.breaks = None if fault is None else ValueError(fault)
            await panel.pick(NOTIFY_SPEC, choice % 3)
            await clock.advance(120)
        said = [r for r in caplog.records if "sent again" in r.message]
        assert [r.levelno for r in said] == [logging.ERROR] * 3

    @pytest.mark.parametrize("recovery", ["retry", "click"])
    async def test_an_outage_after_lux_took_a_scene_is_a_new_one(
        self,
        panel: Panel,
        clock: ManualClock,
        caplog: pytest.LogCaptureFixture,
        recovery: str,
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        if recovery == "retry":
            await clock.advance(60)
        else:
            await panel.click_menu()
        caplog.clear()

        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 0)

        said = [r.levelno for r in caplog.records if "luxd unavailable" in r.message]
        assert said == [logging.WARNING]


class TestTheUserDuringARetry:
    """The user's close and menu click win over a scene waiting to go out again."""

    async def test_closing_the_panel_ends_the_retries(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        await panel.click_close()
        assert clock.is_idle
        panel.lux.calls.clear()

        await clock.advance(60)
        panel.guard.connected()
        await settle()

        assert (panel.lux.window, panel.lux.calls) == ({}, [])

    @pytest.mark.parametrize("lost", ["is_down", "has_port"])
    async def test_a_close_lux_misses_still_ends_the_retries(
        self, panel: Panel, clock: ManualClock, lost: str
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.has_port = lost != "has_port"
        with pytest.raises(HubUnavailableError):
            await panel.click_close()
        assert clock.is_idle

    @pytest.mark.parametrize("outcome", ["taken", "refused", "lost"])
    async def test_a_retry_that_ends_after_the_close_does_not_reopen_the_panel(
        self, panel: Panel, clock: ManualClock, outcome: str
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        panel.lux.answers.clear()
        await clock.advance(1)  # the retry now waits for lux to answer

        close = asyncio.create_task(panel.click_close())
        await settle()
        panel.lux.refusal = REFUSED if outcome == "refused" else None
        panel.lux.loses_the_next = outcome == "lost"
        panel.lux.answers.set()
        await close
        await settle()
        panel.lux.calls.clear()

        await clock.advance(60)
        await panel.switch_provider()

        assert (panel.lux.window, panel.lux.calls) == ({}, [])
        assert clock.is_idle

    async def test_a_menu_click_opens_the_panel_with_the_current_settings(
        self, panel: Panel, clock: ManualClock
    ) -> None:
        panel.lux.is_down = True
        await panel.pick(NOTIFY_SPEC, 2)
        panel.lux.is_down = False
        panel.lux.restart()

        await panel.click_menu()

        assert panel.value(NOTIFY_SPEC) == 2
        assert clock.is_idle

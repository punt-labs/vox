"""Tests for :mod:`punt_vox.panel.panel_notice`."""

from __future__ import annotations

from punt_vox.panel.panel_notice import PanelNotice


class TestSilent:
    def test_message_is_empty(self) -> None:
        assert PanelNotice.silent().message == ""

    def test_equal_to_another_silent_instance(self) -> None:
        assert PanelNotice.silent() == PanelNotice.silent()


class TestVoxdUnavailable:
    def test_carries_a_non_empty_message(self) -> None:
        assert PanelNotice.voxd_unavailable().message != ""

    def test_distinct_from_silent(self) -> None:
        assert PanelNotice.voxd_unavailable() != PanelNotice.silent()


class TestVoxdRejected:
    def test_message_carries_the_reason_voxd_gave(self) -> None:
        assert "no such voice" in PanelNotice.voxd_rejected("no such voice").message

    def test_distinct_from_the_unreachable_warning(self) -> None:
        # Reached-and-refused is a different failure from never-reached, and
        # the scene must not blame the wrong one.
        assert PanelNotice.voxd_rejected("boom") != PanelNotice.voxd_unavailable()

    def test_distinct_from_silent(self) -> None:
        assert PanelNotice.voxd_rejected("boom") != PanelNotice.silent()


class TestNoVoiceSelected:
    def test_asks_for_a_speaker(self) -> None:
        message = PanelNotice.no_voice_selected().message
        assert message == "⚠ pick a speaker first -- there is nothing to preview yet"


class TestWriteFailed:
    def test_message_names_the_setting_and_the_reason(self) -> None:
        message = PanelNotice.write_failed(
            "Notify", "/r/vox.md: no closing ---"
        ).message
        assert message == "⚠ couldn't save Notify: /r/vox.md: no closing ---"

    def test_a_reason_of_several_lines_stays_on_the_status_line(self) -> None:
        message = PanelNotice.write_failed("Voice", "disk full\n  try later").message
        assert message == "⚠ couldn't save Voice: disk full try later"

    def test_an_unreachable_voxd_does_not_hide_the_reason(self) -> None:
        notice = PanelNotice.write_failed_and_voxd_unavailable("Voice", "disk full")
        assert notice.message == (
            "⚠ couldn't save Voice: disk full -- voxd is unreachable too"
        )

    def test_a_refused_reread_does_not_hide_the_reason(self) -> None:
        notice = PanelNotice.write_failed_and_voxd_rejected(
            "Voice", "disk full", "unknown provider"
        )
        assert notice.message == (
            "⚠ couldn't save Voice: disk full"
            " -- voxd also refused to say what is saved: unknown provider"
        )

    def test_distinct_from_silent(self) -> None:
        failed = PanelNotice.write_failed("notify", "disk full")
        assert failed != PanelNotice.silent()

"""Tests for :mod:`punt_vox.panel.panel_scene`."""

from __future__ import annotations

from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.state import PanelState


def _scene(
    notice: PanelNotice | None = None,
    provider: str | None = "elevenlabs",
    model: str | None = "eleven_v3",
) -> PanelScene:
    """Return the reference scene, optionally carrying *notice*.

    ``None`` for *notice* means "no notice given", which the scene renders
    as its own silent default -- not a notice that failed to be produced.
    """
    state = PanelState(
        notify="y",
        speak="n",
        voice="aria",
        roster=("aria", "roger"),
        provider=provider,
        model=model,
    )
    return PanelScene(
        state,
        notice=notice if notice is not None else PanelNotice.silent(),
    )


class TestFrame:
    def test_the_frame_id_is_the_frame_the_scene_lands_in(self) -> None:
        # The menu entry names this frame so the display can reopen it; a scene
        # pushed into a differently-named frame would leave the entry reopening
        # nothing.
        request = _scene().render_request()
        assert request.frame is not None
        assert (request.frame.frame_id or request.scene_id) == PanelScene.FRAME_ID

    def test_declares_no_size_so_lux_fits_the_frame_to_its_content(self) -> None:
        request = _scene().render_request()
        assert request.frame is not None
        assert request.frame.size is None

    def test_does_not_ask_for_auto_resize(self) -> None:
        request = _scene().render_request()
        assert request.frame is not None
        assert request.frame.flags is not None
        assert not request.frame.flags.auto_resize

    def test_the_frame_floats_above_the_tiles(self) -> None:
        request = _scene().render_request()
        assert request.frame is not None
        assert request.frame.flags is not None
        assert request.frame.flags.floating


class TestStatusLine:
    def test_silent_notice_renders_an_empty_status_line(self) -> None:
        request = _scene().render_request()
        status = request.elements[0]
        assert status["id"] == "vox.panel.status"
        assert status["content"] == ""

    def test_warning_notice_renders_its_message(self) -> None:
        notice = PanelNotice.voxd_unavailable()
        request = _scene(notice=notice).render_request()
        status = request.elements[0]
        assert status["content"] == notice.message

    def test_scene_shape_is_unchanged_between_silent_and_warning(self) -> None:
        silent = _scene().render_request()
        warning = _scene(notice=PanelNotice.voxd_unavailable()).render_request()
        assert len(silent.elements) == len(warning.elements)
        assert [e["id"] for e in silent.elements] == [e["id"] for e in warning.elements]


class TestElements:
    def test_carries_both_radios_and_the_voice_row(self) -> None:
        request = _scene().render_request()
        ids = [e["id"] for e in request.elements]
        assert "vox.panel.notify" in ids
        assert "vox.panel.speak" in ids
        assert "vox.panel.voice.row" in ids

    def test_the_voice_list_is_named_speaker(self) -> None:
        elements = {e["id"]: e for e in _scene().render_request().elements}
        row = elements["vox.panel.voice.row"]["children"]
        assert isinstance(row, list)
        assert row[0]["label"] == "Speaker"

    def test_says_once_that_voice_off_still_plays_chimes(self) -> None:
        request = _scene().render_request()
        assert str(request.elements).count("chimes") == 1

    def test_carries_the_voice_engine_trio(self) -> None:
        request = _scene().render_request()
        ids = [e["id"] for e in request.elements]
        assert "vox.panel.voice_engine" in ids
        assert "vox.panel.provider" in ids
        assert any(
            str(element["id"]).startswith("vox.panel.model.")
            for element in request.elements
        )

    def test_voice_engine_section_precedes_the_provider_combo(self) -> None:
        request = _scene().render_request()
        ids = [e["id"] for e in request.elements]
        assert ids.index("vox.panel.voice_engine") < ids.index("vox.panel.provider")
        model = next(e for e in request.elements if e.get("label") == "Model")
        assert ids.index("vox.panel.provider") < ids.index(model["id"])

    def test_provider_current_is_highlighted(self) -> None:
        request = _scene(provider="openai").render_request()
        provider_combo = next(
            e for e in request.elements if e["id"] == "vox.panel.provider"
        )
        items = provider_combo["items"]
        assert isinstance(items, list)
        assert provider_combo["selected"] == items.index("openai")

    def test_model_list_reflects_the_current_provider(self) -> None:
        # OpenAI's models: tts-1, tts-1-hd, gpt-4o-mini-tts.
        request = _scene(provider="openai", model="tts-1-hd").render_request()
        model_combo = next(e for e in request.elements if e.get("label") == "Model")
        assert model_combo["items"] == [
            "(none)",
            "tts-1",
            "tts-1-hd",
            "gpt-4o-mini-tts",
        ]
        assert model_combo["selected"] == 2

    def test_modelless_provider_renders_the_sentinel(self) -> None:
        # Polly has no user-selectable model.
        request = _scene(provider="polly", model=None).render_request()
        model_combo = next(e for e in request.elements if e.get("label") == "Model")
        assert model_combo["items"] == ["(no models)"]
        assert "handlers" not in model_combo

    def test_a_fresh_repo_claims_no_provider_and_no_voice(self) -> None:
        """The panel must not assert settings the daemon does not hold.

        An unconfigured repo must not display ElevenLabs as an implicit provider.
        """
        request = _scene(provider=None, model=None).render_request()
        provider_combo = next(
            e for e in request.elements if e["id"] == "vox.panel.provider"
        )
        items = provider_combo["items"]
        assert isinstance(items, list)
        assert items[0] == "(none)"
        assert provider_combo["selected"] == 0

    def test_missing_provider_renders_the_sentinel_and_no_handlers(self) -> None:
        """No provider chosen means no model list -- and nothing to click.

        A provider without selectable models must not display ElevenLabs models.
        """
        request = _scene(provider=None, model=None).render_request()
        model_combo = next(e for e in request.elements if e.get("label") == "Model")
        assert model_combo["items"] == ["(no models)"]
        assert "handlers" not in model_combo

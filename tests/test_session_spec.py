"""SessionSpec stamps a request with its repo and vibe tags, and nothing else."""

from __future__ import annotations

from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec


def test_the_repo_rides_on_the_request() -> None:
    spec = SessionSpec(None, "/work/a").fill(SynthesisSpec())

    assert spec.repo == "/work/a"


def test_provider_model_and_voice_are_left_for_the_daemon() -> None:
    spec = SessionSpec("[calm]", "/work/a").fill(SynthesisSpec())

    assert (spec.provider, spec.model, spec.voice) == (None, None, None)


def test_a_voice_the_caller_named_is_kept() -> None:
    spec = SessionSpec(None, "/work/a").fill(SynthesisSpec(voice="george"))

    assert spec.voice == "george"


def test_unset_vibe_tags_come_from_the_session() -> None:
    assert SessionSpec("[calm]").fill(SynthesisSpec()).vibe_tags == "[calm]"


def test_vibe_tags_the_caller_named_win() -> None:
    spec = SessionSpec("[calm]").fill(SynthesisSpec(vibe_tags="[excited]"))

    assert spec.vibe_tags == "[excited]"


def test_outside_a_repo_the_request_names_none() -> None:
    assert SessionSpec(None).fill(SynthesisSpec()).repo is None

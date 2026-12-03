"""The two screens: named credential shapes, and the brief's stricter one."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.brief_screen import BriefScreen

_SHA = "4f2a9c1e7b3d5a8f0c6e2b9d1a7f4c3e8b5d0a92"
_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def test_a_named_shape_is_found_by_both_screens() -> None:
    assert BriefScreen.named_kind(_KEY) == "an API key"
    assert BriefScreen.kind(_KEY) == "an API key"


def test_a_git_sha_is_no_named_shape_but_the_brief_still_refuses_it() -> None:
    assert BriefScreen.named_kind(_SHA) is None
    assert BriefScreen.kind(_SHA) == "a long random string"


@pytest.mark.parametrize("hidden", ["sk-\u200b" + _KEY[3:], "\uff53k-" + _KEY[3:]])
def test_the_named_screen_reads_the_text_as_the_model_would(hidden: str) -> None:
    assert BriefScreen.named_kind(hidden) == "an API key"

"""The two screens: named credential shapes, and the brief's stricter one."""

from __future__ import annotations

import time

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


def _kind(text: str) -> str | None:
    return BriefScreen.named_kind(text)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("key sk_" + "a1B2c3D4e5F6g7H8i9J0k1L2", "an API key"),  # ElevenLabs
        ("hf_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z", "an API key"),
        ("sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc", "an API key"),
        ("rk_test_" + "4eC39HqLyjWD", "an API key"),
        ("Authorization: Basic dXNlcjpwYXNzd29yZDEyMw==", "a basic-auth credential"),
        ('{"password": "hunter2hunter2"}', "a credential assignment"),
        ("{'api_key': 'abcdef123456'}", "a credential assignment"),
        ('"token" : "abcdef123456"', "a credential assignment"),
    ],
)
def test_each_added_shape_is_named(text: str, kind: str) -> None:
    assert _kind(text) == kind


@pytest.mark.parametrize(
    "text",
    [
        "the token budget is large",
        "Basic internationalization of the strings",
        "Basic setup is done",
        "sk_ is the prefix of the key",
        "hf_ is the Hugging Face prefix",
        "sk_live_ keys start with that",
        "the secret is out",
        "rotate the api_key soon",
        "hf_short",
    ],
)
def test_ordinary_text_passes_the_added_shapes(text: str) -> None:
    assert _kind(text) is None


def test_one_unbroken_token_of_200000_characters_is_screened_in_linear_time() -> None:
    started = time.perf_counter()
    BriefScreen.kind("p" * 200_000)
    BriefScreen.named_kind("p" * 200_000)
    BriefScreen.named_kind("a1" * 100_000)
    BriefScreen.named_kind("eyJ" * 66_667)
    assert time.perf_counter() - started < 2.0


@pytest.mark.parametrize(
    "text",
    [
        "https://user:hunter2@example.com/x",
        "see xhttps://user:hunter2@example.com",
        "1https://user:hunter2@example.com",
        "ssh+git://deploy:hunter2@host:22",
        "a" * 5_000 + "://user:hunter2@host",
    ],
)
def test_a_password_in_a_url_is_still_named(text: str) -> None:
    assert BriefScreen.named_kind(text) == "a password in a URL"


@pytest.mark.parametrize(
    "text", ["https://example.com/a:b@c", "://user:pw@host", "9://user:pw@host"]
)
def test_a_url_without_a_scheme_letter_or_password_is_not_named(text: str) -> None:
    assert BriefScreen.named_kind(text) != "a password in a URL"


@pytest.mark.parametrize(
    "text",
    [
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r",
        "token xeyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3.abcdefghijklmnop end",
        "eyJeyJeyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3.abcdefghijklmnop",
        "x.y.zzzzzzzzzz.eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0.abcdefghijkl",
    ],
)
def test_a_jwt_is_still_named(text: str) -> None:
    assert BriefScreen.named_kind(text) == "a token"


@pytest.mark.parametrize(
    "text",
    [
        "eyJshort.eyJshort.eyJshort",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3",
        "abcdefghijklmnop.eyJzdWIiOiIxMjM0NTY3.abcdefghijklmnop",
        "eyJhbGciOiJIUzI1NiJ9 . eyJzdWIiOiIxMjM0NTY3 . abcdefghijklmnop",
    ],
)
def test_text_that_is_not_a_jwt_is_not_named_a_token(text: str) -> None:
    assert BriefScreen.named_kind(text) != "a token"

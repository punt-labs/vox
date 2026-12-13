"""The two screens: named credential shapes, and the brief's stricter one."""

from __future__ import annotations

import time

import pytest

from punt_vox.voxd.voice_call.brief_screen import BriefScreen

from .work_meter import WorkMeter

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


# Four times the input costs about four times the work in linear time and
# sixteen times in quadratic time. Work is counted in Python bytecode
# instructions, which no load on the host changes, so a ratio of eight lies
# between the two by a factor of two each way.
_SMALL = 12_500
_GROWTH = 4
_LINEAR_RATIO = 4
_QUADRATIC_RATIO = 16
_MAX_RATIO = 8


def _instructions(text: str) -> int:
    return WorkMeter.measure(lambda: BriefScreen.kind(text))


@pytest.mark.parametrize("unit", ["p", "a1", "eyJ", "sk-", "Bearer ", "a://"])
def test_screening_work_grows_in_proportion_to_the_input_not_its_square(
    unit: str,
) -> None:
    BriefScreen.kind(unit)  # Warm up: the first call pays for lazy setup.
    small = _instructions(unit * (_SMALL // len(unit)))
    large = _instructions(unit * (_SMALL * _GROWTH // len(unit)))
    assert large < small * _MAX_RATIO, (
        f"{_GROWTH}x the input took {large / small:.1f}x the instructions "
        f"(linear is about {_LINEAR_RATIO}x, quadratic {_QUADRATIC_RATIO}x)"
    )


# The regex engine's work is one C call the instruction count cannot see, so a
# backtracking pattern (the ReDoS risk of screening untrusted text) is caught by
# a clock, made hard to trip by noise: the thread's CPU time, which a busy
# host's scheduler does not inflate, the best of many alternating runs per
# size, a ratio ceiling above linear's 4x that only a blowup reaches, and an
# absolute ceiling roughly 20x the slowest measured time.
_REGEX_RUNS = 9
_REGEX_MAX_RATIO = 12
_REGEX_MAX_SECONDS = 1.5
_ADVERSARIAL_UNITS = [
    "p",
    "a1",
    "eyJ",
    "sk-",
    "sk_",
    "hf_",
    "gh",
    "xox",
    "Bearer ",
    "Basic ",
    "a://",
    "://a:",
    "-----BEGIN ",
    "password=",
    '"token": "',
    "a.",
    "eyJ.",
    "A1/",
]


def _best_seconds(small: str, large: str) -> tuple[float, float]:
    """Time both inputs on alternating runs; a slow moment then hits both alike."""
    BriefScreen.kind(small)  # Warm up: the first call pays for lazy setup.
    best = [float("inf"), float("inf")]
    for _ in range(_REGEX_RUNS):
        for index, text in enumerate((small, large)):
            started = time.thread_time()
            BriefScreen.kind(text)
            best[index] = min(best[index], time.thread_time() - started)
    return best[0], best[1]


@pytest.mark.parametrize("unit", _ADVERSARIAL_UNITS)
def test_no_screening_pattern_backtracks_catastrophically(unit: str) -> None:
    small, large = _best_seconds(
        unit * (_SMALL // len(unit)), unit * (_SMALL * _GROWTH // len(unit))
    )
    assert large < _REGEX_MAX_SECONDS, f"{large:.2f}s for {unit!r} repeated"
    assert large < small * _REGEX_MAX_RATIO, (
        f"{_GROWTH}x the input of {unit!r} took {large / small:.1f}x as long "
        f"(linear is about {_LINEAR_RATIO}x, quadratic {_QUADRATIC_RATIO}x)"
    )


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

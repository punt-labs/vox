"""The two screens: named credential shapes, and the brief's stricter one."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from punt_vox.daemon.voice_call.brief_screen import BriefScreen

from .work_meter import WorkMeter

_SHA = "4f2a9c1e7b3d5a8f0c6e2b9d1a7f4c3e8b5d0a92"
_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def test_a_named_shape_is_found_by_both_screens() -> None:
    assert BriefScreen(_KEY).named_kind() == "an API key"
    assert BriefScreen(_KEY).kind() == "an API key"


def test_a_git_sha_is_no_named_shape_but_the_brief_still_refuses_it() -> None:
    assert BriefScreen(_SHA).named_kind() is None
    assert BriefScreen(_SHA).kind() == "a long random string"


@pytest.mark.parametrize("hidden", ["sk-\u200b" + _KEY[3:], "\uff53k-" + _KEY[3:]])
def test_the_named_screen_reads_the_text_as_the_model_would(hidden: str) -> None:
    assert BriefScreen(hidden).named_kind() == "an API key"


def _kind(text: str) -> str | None:
    return BriefScreen(text).named_kind()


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


@dataclass(frozen=True, slots=True)
class _Case:
    """An input that grows with ``size`` and what the screen should call it."""

    name: str
    build: Callable[[int], str]
    expected: str | None

    @classmethod
    def repeating(cls, unit: str, expected: str | None = None) -> _Case:
        """Return the case of ``unit`` repeated to ``size`` characters."""
        return cls(unit, lambda size: unit * (size // len(unit)), expected)


# Four times the input costs about four times the work in linear time and
# sixteen times in quadratic time. Python-level work (the loops, joins and
# generator expressions of the screen, not the regex engine) is counted in
# bytecode instructions, which no load on the host changes, so a ratio of eight
# lies between the two by a factor of two each way.
_SMALL = 12_500
_GROWTH = 4
_LINEAR_RATIO = 4
_QUADRATIC_RATIO = 16
_MAX_RATIO = 8

_PYTHON_LEVEL_CASES = [
    # The run checks: a long run, one joined across separators, a base64 run.
    _Case.repeating("p"),
    _Case.repeating("a1", "a long random string"),
    _Case.repeating("Ab1-", "a long random string"),
    _Case.repeating("aB1/", "a secret key"),
    # _Jwt: many short runs joined by dots, none long enough to be a token.
    _Case.repeating("eyJ."),
    _Case.repeating("a.b."),
    _Case.repeating("eyJ"),
    # _UrlPassword: a hit whose scheme check walks left over ``size`` characters.
    _Case("scheme", lambda size: "a" * size + "://u:p@h", "a password in a URL"),
    # A hit with no scheme letter to its left: the walk runs and finds nothing.
    _Case.repeating("://u:p@"),
]


def _instructions(text: str) -> int:
    return WorkMeter.measure(lambda: BriefScreen(text).kind())


@pytest.mark.parametrize("case", _PYTHON_LEVEL_CASES, ids=lambda case: case.name)
def test_python_level_screening_work_grows_in_proportion_to_the_input_not_its_square(
    case: _Case,
) -> None:
    # The case must reach the path it names, so its kind is checked first.
    assert BriefScreen(case.build(_SMALL)).kind() == case.expected
    small = _instructions(case.build(_SMALL))
    large = _instructions(case.build(_SMALL * _GROWTH))
    assert large < small * _MAX_RATIO, (
        f"{_GROWTH}x the input took {large / small:.1f}x the instructions "
        f"(linear is about {_LINEAR_RATIO}x, quadratic {_QUADRATIC_RATIO}x)"
    )


# The regex engine's work is one C call the instruction count cannot see, so a
# backtracking pattern (the ReDoS risk of screening untrusted text) is caught by
# a clock, made hard to trip by noise: the thread's CPU time, which a busy
# host's scheduler does not inflate, the best of many alternating runs per
# size, a ratio ceiling above linear's 4x that only a blowup reaches, and an
# absolute ceiling far above the slowest measured time (tens of milliseconds).
# A catastrophic pattern would hold the interpreter in one C call, so each case
# is timed in a child process that the test abandons after a hard bound.
_REGEX_RUNS = 9
_REGEX_MAX_RATIO = 12
_REGEX_MAX_SECONDS = 1.5
_REGEX_HARD_BOUND_SECONDS = 20


def _no_match(unit: str) -> _Case:
    return _Case.repeating(unit, None)


# A case whose ``expected`` is ``None`` must screen as ordinary text: text the
# screen names is answered at once and never makes the engine backtrack. Units
# sit one character short of their pattern's shape, so every candidate the
# engine starts fails after reading nearly all of it.
_REGEX_CASES = [
    _no_match("p"),
    _no_match("sk-" + "a" * 15 + " "),
    _no_match("sk_" + "a" * 19 + " "),
    _no_match("sk_live_" + "a" * 9 + " "),
    _no_match("hf_" + "a" * 29 + " "),
    _no_match("ghp_" + "a" * 19 + " "),
    _no_match("github_pat_" + "a" * 19 + " "),
    _no_match("glpat-" + "a" * 19 + " "),
    _no_match("xoxb-" + "a" * 9 + " "),
    _no_match("AKIA" + "A" * 15 + " "),
    _no_match("AIza" + "a" * 29 + " "),
    _no_match("lin_api_" + "a" * 19 + " "),
    _no_match("Bearer " + "a" * 19 + " "),
    _no_match("Basic " + "a" * 15 + " "),
    _no_match("a://"),
    _no_match("://a:"),
    _no_match("-----BEGIN "),
    _no_match("password=ab "),
    _no_match("token: ab "),
    _no_match("password"),
    _no_match("token"),
    _no_match("eyJ."),
    _no_match("a."),
    # One candidate whose body grows with the input.
    _Case("private key body", lambda size: "-----BEGIN " + "A" * size, None),
    _Case("private key words", lambda size: "-----BEGIN " + "A " * (size // 2), None),
    _Case("url userinfo", lambda size: "://" + "a" * size + ":" + "b" * size, None),
    _Case("url colons", lambda size: "://" + "a:" * (size // 2), None),
    _Case("url scheme", lambda size: "a" * size + "://u:p@h", "a password in a URL"),
    _Case("bearer body", lambda size: "Bearer " + "a" * size, "a bearer token"),
    _Case("assignment gap", lambda size: "password" + " " * size + "x", None),
]

# Run in the child: read both texts, time the screen on each, report the kind.
_TIMING_SCRIPT = """
import json, sys, time
from punt_vox.daemon.voice_call.brief_screen import BriefScreen

job = json.load(sys.stdin)
small, large = job["small"], job["large"]
kind = BriefScreen(small).kind()
best = [float("inf"), float("inf")]
for _ in range(job["runs"]):
    for index, text in enumerate((small, large)):
        started = time.thread_time()
        BriefScreen(text).kind()
        best[index] = min(best[index], time.thread_time() - started)
print(json.dumps({"small": best[0], "large": best[1], "kind": kind}))
"""


def _timed_in_child(case: _Case) -> dict[str, float | str | None]:
    """Return the best CPU seconds and the kind for ``case``, or fail on a hang."""
    job = {
        "small": case.build(_SMALL),
        "large": case.build(_SMALL * _GROWTH),
        "runs": _REGEX_RUNS,
    }
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", _TIMING_SCRIPT],
            input=json.dumps(job),
            capture_output=True,
            text=True,
            timeout=_REGEX_HARD_BOUND_SECONDS,
            check=True,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(
            f"screening {case.name!r} took over {_REGEX_HARD_BOUND_SECONDS}s: "
            "a pattern is backtracking catastrophically"
        )
    result: dict[str, float | str | None] = json.loads(done.stdout)
    return result


@pytest.mark.parametrize("case", _REGEX_CASES, ids=lambda case: case.name)
def test_no_screening_pattern_backtracks_catastrophically(case: _Case) -> None:
    result = _timed_in_child(case)
    small, large = result["small"], result["large"]
    assert isinstance(small, float)
    assert isinstance(large, float)
    assert result["kind"] == case.expected, f"{case.name!r} screened as {result}"
    assert large < _REGEX_MAX_SECONDS, f"{large:.2f}s for {case.name!r}"
    assert large < small * _REGEX_MAX_RATIO, (
        f"{_GROWTH}x the input of {case.name!r} took {large / small:.1f}x as long "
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
    assert BriefScreen(text).named_kind() == "a password in a URL"


@pytest.mark.parametrize(
    "text", ["https://example.com/a:b@c", "://user:pw@host", "9://user:pw@host"]
)
def test_a_url_without_a_scheme_letter_or_password_is_not_named(text: str) -> None:
    assert BriefScreen(text).named_kind() != "a password in a URL"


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
    assert BriefScreen(text).named_kind() == "a token"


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
    assert BriefScreen(text).named_kind() != "a token"

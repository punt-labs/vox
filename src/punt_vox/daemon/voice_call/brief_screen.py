"""Spot text that looks like a credential, naming the kind not the text."""

from __future__ import annotations

import re
import unicodedata
from typing import ClassVar, Final, Protocol, Self, final

__all__ = ["BriefScreen"]


class _Shape(Protocol):
    """What the screen needs of a credential shape: a search it can ask."""

    def search(self, string: str) -> object:
        """Return a truthy value when ``string`` holds the shape."""
        ...


@final
class _Jwt:
    """A JWT, ``eyJ...part.part``, found by reading each run of its characters once.

    One pattern for the three parts retries from every ``eyJ`` of a long run
    (quadratic), so the runs are read once and each run of three joined by dots
    is checked: ten characters after an ``eyJ`` in the first, ten in the second
    and ten at the start of the third.
    """

    __slots__ = ()
    _RUN: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]+")
    _PART: Final = 10

    def search(self, string: str) -> bool:
        """Return whether ``string`` holds a JWT."""
        runs = [(m.start(), m.end()) for m in self._RUN.finditer(string)]
        return any(self._is_jwt(string, *runs[i : i + 3]) for i in range(len(runs) - 2))

    @classmethod
    def _is_jwt(cls, string: str, *runs: tuple[int, int]) -> bool:
        (s1, e1), (s2, e2), (s3, e3) = runs
        if string[e1:s2] != "." or string[e2:s3] != ".":
            return False
        head = string.find("eyJ", s1, e1)
        return (
            head >= 0
            and e1 - head - 3 >= cls._PART
            and e2 - s2 >= cls._PART
            and e3 - s3 >= cls._PART
        )


@final
class _UrlPassword:
    """A password in a URL, ``scheme://user:password@``, found in linear time.

    The scheme is a letter then letters, digits and ``+.-``. Searching for it
    with one pattern retries from every letter of a long run (quadratic), so the
    literal ``://`` is found first and the scheme is checked to its left.
    """

    __slots__ = ()
    _AUTHORITY: ClassVar[re.Pattern[str]] = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
    _SCHEME_CHARS: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9+.-]*")

    def search(self, string: str) -> bool:
        """Return whether ``string`` holds a URL with a password."""
        return any(
            self._has_scheme(string, hit.start())
            for hit in self._AUTHORITY.finditer(string)
        )

    @classmethod
    def _has_scheme(cls, string: str, end: int) -> bool:
        """Return whether the run of scheme characters before ``end`` has a letter."""
        start = end
        while start and cls._SCHEME_CHARS.fullmatch(string[start - 1]):
            start -= 1
        return any(c.isascii() and c.isalpha() for c in string[start:end])


# Each entry: what the match is called in the refusal, and its shape. Only the
# generic ``sk-`` prefix keeps a word boundary (without it ``task-...`` matches);
# the rest are distinctive enough that a boundary only lets ``xghp_`` through.
_SHAPES: Final[tuple[tuple[str, _Shape], ...]] = (
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "an API key",
        re.compile(
            r"(?:\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"
            r"|gh[pousr]_[A-Za-z0-9]{20,}"
            r"|github_pat_[A-Za-z0-9_]{20,}"
            r"|glpat-[A-Za-z0-9_-]{20,}"
            r"|xox[abprs]-[A-Za-z0-9-]{10,}"
            r"|AKIA[0-9A-Z]{16}"
            r"|AIza[0-9A-Za-z_-]{30,}"
            r"|lin_api_[A-Za-z0-9]{20,}"
            r"|\bsk_\w{20,}"  # ElevenLabs
            r"|\bhf_[A-Za-z0-9]{30,}"  # Hugging Face
            r"|\b[sr]k_(?:live|test)_[A-Za-z0-9]{10,})"  # Stripe
        ),
    ),
    ("a bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    (
        "a basic-auth credential",
        # A capital or digit after the first letter tells base64 from a long word.
        re.compile(r"\bBasic\s+(?=[A-Za-z0-9+/]+[A-Z0-9+/])[A-Za-z0-9+/]{16,}"),
    ),
    ("a token", _Jwt()),
    ("a password in a URL", _UrlPassword()),
    (
        "a credential assignment",
        re.compile(
            r"(?:password|passwd|secret|token|api[_-]?key)[\"']?\s*[=:]\s*[\"']?\S{6,}",
            re.IGNORECASE,
        ),
    ),
)
# A long unbroken run that mixes letters and digits is a secret, not a name.
_RUN: Final = re.compile(r"[A-Za-z0-9]{32,}")
# A base64-style run: ``/`` and ``+`` are part of the secret, so they must not
# split it.
_BASE64: Final = re.compile(r"[A-Za-z0-9+/]{40,}")
_SEPARATORS: Final = str.maketrans("", "", "-_/+")


@final
class BriefScreen:
    """Name the kind of credential a text resembles; it is a backstop, not a promise.

    The text is screened as the model's reader would see it: compatibility
    forms folded (full-width letters become ASCII) and invisible format
    characters dropped, so a zero-width space cannot split a key.
    """

    __slots__ = ("_seen", "_text")
    _text: str
    _seen: str

    def __new__(cls, text: str) -> Self:
        """Create the screen for ``text``, held as the model's reader would see it."""
        self = super().__new__(cls)
        self._text = text
        folded = unicodedata.normalize("NFKC", text)
        self._seen = "".join(c for c in folded if unicodedata.category(c) != "Cf")
        return self

    def kind(self) -> str | None:
        """Return what the text looks like, or ``None`` when it looks ordinary."""
        if not self._seen:  # nothing to screen
            return None
        return self.named_kind() or self._run_kind()

    def named_kind(self) -> str | None:
        """Return the named credential shape the text holds, or ``None``.

        For text such as a tool's error, where a long unbroken run is usually a
        commit hash, a digest or a path and no reason to hold the text back.
        """
        return next((name for name, shape in _SHAPES if shape.search(self._seen)), None)

    def _run_kind(self) -> str | None:
        """Return what a long unbroken run in the text looks like, if any."""
        if any(self._is_random(run) for run in _RUN.findall(self._seen)):
            return "a long random string"
        if any(self._is_mixed(run) for run in _BASE64.findall(self._seen)):
            return "a secret key"
        if self._joined_run():
            return "a long random string"
        return None

    def _joined_run(self) -> bool:
        """Return whether a secret hides in separators: ``ab-cd_ef/gh`` is one run."""
        joined = self._seen.translate(_SEPARATORS)
        return any(self._is_mixed(run) for run in _RUN.findall(joined))

    @staticmethod
    def _is_random(run: str) -> bool:
        return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)

    @staticmethod
    def _is_mixed(run: str) -> bool:
        """Return whether a run has a digit, an upper and a lower case letter."""
        return (
            any(c.isdigit() for c in run)
            and any(c.isupper() for c in run)
            and any(c.islower() for c in run)
        )

"""Spot text that looks like a credential, naming the kind not the text."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, final

__all__ = ["BriefScreen"]

# Each entry: what the match is called in the refusal, and its shape. Only the
# generic ``sk-`` prefix keeps a word boundary (without it ``task-...`` matches);
# the rest are distinctive enough that a boundary only lets ``xghp_`` through.
_SHAPES: Final = (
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
    (
        "a token",
        re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ),
    (
        "a password in a URL",
        re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"),
    ),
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

    __slots__ = ()

    @classmethod
    def kind(cls, text: str) -> str | None:
        """Return what ``text`` looks like, or ``None`` when it looks ordinary."""
        return cls.named_kind(text) or cls._run_kind(cls._seen(text))

    @classmethod
    def named_kind(cls, text: str) -> str | None:
        """Return the named credential shape ``text`` holds, or ``None``.

        For text such as a tool's error, where a long unbroken run is usually a
        commit hash, a digest or a path and no reason to hold the text back.
        """
        seen = cls._seen(text)
        return next((name for name, shape in _SHAPES if shape.search(seen)), None)

    @classmethod
    def _run_kind(cls, seen: str) -> str | None:
        """Return what a long unbroken run in ``seen`` looks like, if any."""
        if any(cls._is_random(run) for run in _RUN.findall(seen)):
            return "a long random string"
        if any(cls._is_mixed(run) for run in _BASE64.findall(seen)):
            return "a secret key"
        if cls._joined_run(seen):
            return "a long random string"
        return None

    @staticmethod
    def _seen(text: str) -> str:
        folded = unicodedata.normalize("NFKC", text)
        return "".join(c for c in folded if unicodedata.category(c) != "Cf")

    @classmethod
    def _joined_run(cls, seen: str) -> bool:
        """Return whether a secret hides in separators: ``ab-cd_ef/gh`` is one run."""
        joined = seen.translate(_SEPARATORS)
        return any(cls._is_mixed(run) for run in _RUN.findall(joined))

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

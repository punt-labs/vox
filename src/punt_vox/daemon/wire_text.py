"""Strip host paths from free-form diagnostic text bound for the wire.

Player stderr, an ``OSError`` string, and a generation reason all embed absolute
host paths -- the home directory and the username inside it. :class:`SafeText`
scans such a string for absolute-path tokens and rewrites each in place: an
in-jail path to its labeled relative form (``recordings/foo.mp3``) via
:func:`relativize_to_data_root`, an out-of-jail path to ``<path>``. The result is
length-capped so a runaway blob cannot bloat a reply. The raw text stays with the
caller for the host-local ``vox.log``.

A path token is an absolute POSIX path of two or more segments
(``/Users/name/foo``), wherever it starts. A quoted path may hold spaces, and so
may the home directory name in a bare one (``/Users/Jane Doe/foo``). A single
slash inside a word (``and/or``) is not a host path and passes through
untouched. Erring toward stripping is the safe direction at a trust boundary: an
unrecognized absolute path is redacted, never emitted.
"""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox.daemon.data_root_boundary import relativize_to_data_root

__all__ = ["SafeText"]

# A directory name that holds spaces: up to four words joined by spaces, none
# holding a quote, a slash or ":;(),". It counts only when a slash follows it.
_SPACED_NAME = r"[^\s'\"/:;(),]+(?:[ \u00a0]+[^\s'\"/:;(),]+){1,3}"

# One directory name: spaced, or a single word.
_NAME = rf"(?:{_SPACED_NAME}|[^\s'\"/]+)"

# A host path, tried as alternatives in order. Nothing anchors where a path may
# start, so one glued to a word ("at/home/...") or opened by any punctuation
# ("file:///", a backtick, "<") is still caught. Erring toward stripping is the
# safe direction at this boundary: a path left in leaks a username, while words
# hidden after a path only cost readability.
#
# 1. A quoted path. An OSError repr quotes its filename, so everything up to the
#    closing quote is path, spaces included ("'/Users/j/My Music/a.mp3'"), and a
#    bytes filename (b'...') too. A span runs to the quote that opened it, so a
#    double-quoted name may hold an apostrophe ("/home/Jane O'Connor/...") and a
#    single-quoted one a double quote; only when no such quote closes it does
#    either quote end it. Any quote may open one, even a closing quote after a
#    word, so a quotation followed by slashed text loses that text.
# 2. A bare path through a Users or home directory, wherever it sits in the
#    path, past doubled slashes or "./". A lower-case users directory (macOS
#    ignores case) counts only at the start of the path or under macOS's System
#    Volumes Data, WSL's mnt drive or var, so an API route's users segment falls
#    to rule 3.
# 3. Any other absolute path of >= 2 segments.
#
# In rules 2 and 3 every directory name before the last may hold spaces
# (_SPACED_NAME: "/Volumes/My Drive/...", "/Users/Jane Doe/..."); the last name
# stops at whitespace. So the words after a path are kept when punctuation ends
# the path ("...a.mp3: Invalid data", "/var/home/jane: Is a directory") or no
# slash follows them within four words ("/data/home/build is missing and/or
# corrupt"). Words a slash does follow within four ("/tmp/x for read/write")
# read as a directory name and are hidden. The two-segment floor leaves a prose
# word with one slash ("and/or") alone.
_ABSOLUTE_PATH = re.compile(
    r"(?<=\")/[^\"\n]*/[^\"\n]*(?=\")"
    r"|(?<=')/[^'\n]*/[^'\n]*(?=')"
    r"|(?<=['\"])/[^'\"\n]*/[^'\"\n]*(?=['\"])"
    r"|(?:(?:/[^\s'\"/]+)*?/+(?:Users|home)"
    r"|(?:/System/Volumes/Data|/mnt/[A-Za-z]|/var)?/+users)/+(?:\./+)*"
    rf"{_NAME}(?:/{_NAME})*/[^\s'\"]+"
    rf"|/{_NAME}(?:/{_NAME})*/[^\s'\"]+"
)

# What a relativized span must not hold, failing closed: a quote; a slash after
# anything but a name character (letter, digit, ".", "-", "_"), which is where a
# host path that rode in after the in-jail start begins (" /home", ",/srv"); or
# a Users or home directory glued on ("x/home/jane").
_UNSAFE_RELATIVE = re.compile(r"['\"]|(?:^|[^\w.\-])/|/(?:[Uu]sers|home)/")

_REDACTED = "<path>"

# The relativized text is capped at this length -- matching the playback stderr
# ceiling -- so an unbounded exception message cannot bloat a status reply.
_MAX_LEN = 2000


@final
class SafeText:
    """Free-form diagnostic text with every host path removed, safe for the wire.

    Built through :meth:`of`, which rewrites each absolute-path token and caps the
    length. The constructor takes the already-safe text; :meth:`of` is the only
    way to produce it from a raw string.
    """

    __slots__ = ("_text",)

    _text: str

    def __new__(cls, text: str) -> Self:
        """Create a safe text."""
        self = super().__new__(cls)
        self._text = text
        return self

    @classmethod
    def of(cls, raw: str, *, cap: int = _MAX_LEN) -> Self:
        """Return *raw* with host paths relativized/stripped and length capped.

        Cap the *input* before the regex, not only the output: ``_ABSOLUTE_PATH``
        backtracks super-linearly, so scanning an uncapped 200k-char many-segment
        string would hang the daemon's event loop on the fault path. Bounding the
        scan to *cap* chars keeps the cost self-contained, independent of caller
        input discipline.
        """
        return cls(_ABSOLUTE_PATH.sub(cls._rewrite_token, cls._capped(raw, cap)))

    @classmethod
    def scrub(cls, raw: str) -> str:
        """Return ``raw`` with host paths removed, as a plain string."""
        return cls.of(raw).text

    @property
    def text(self) -> str:
        """Return the prefix-free, length-capped text safe to send to a client."""
        return self._text

    def __str__(self) -> str:
        return self._text

    @classmethod
    def _rewrite_token(cls, match: re.Match[str]) -> str:
        """Return an in-jail token's relative form, else the redaction marker.

        A quoted span runs to its closing quote, so one that starts in the jail can
        carry a later host path ("<state>/a.mp3 failed; see /home/j/x") or another
        quotation. Relativizing it would hand that path to the client, so a
        relative form holding a quote or a rooted slash is redacted whole.
        """
        text = cls._relative(match.group())
        return _REDACTED if _UNSAFE_RELATIVE.search(text) else text

    @staticmethod
    def _relative(token: str) -> str:
        """Return *token*'s path relative to its data root, else the marker."""
        rel = relativize_to_data_root(token)
        return _REDACTED if rel is None else str(rel.path)

    @staticmethod
    def _capped(text: str, cap: int) -> str:
        """Return *text* clipped to *cap* chars, noting how many were dropped."""
        if len(text) <= cap:
            return text
        dropped = len(text) - cap
        return f"{text[:cap]}… [+{dropped} chars]"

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

from punt_vox.voxd.data_root_boundary import relativize_to_data_root

__all__ = ["SafeText"]

# A host path, tried as three alternatives in order. Nothing anchors where a path
# may start, so one glued to a word ("at/home/...") or opened by any punctuation
# ("file:///", a backtick, "<") is still caught: erring toward stripping is the
# safe direction here.
#
# 1. A quoted path. An OSError repr quotes its filename, so everything up to the
#    closing quote is path, spaces included ("'/Users/j/My Music/a.mp3'"), and a
#    bytes filename (b'...') too. A span runs to the quote that opened it, so a
#    double-quoted name may hold an apostrophe ("/home/Jane O'Connor/...") and a
#    single-quoted one a double quote; only when no such quote closes it does
#    either quote end it. Any quote may open one, even a closing quote after a
#    word: a quotation followed by slashed text then loses that text, which is
#    the safe way to be wrong.
# 2. A bare path through a Users or home directory where home directories live:
#    at the start of the path, or under macOS's System Volumes Data, WSL's mnt
#    drive or var, past doubled slashes or "./". A users or home segment deeper
#    in some other path (an API route) is not a home directory and gets rule 3.
#    The home directory name may hold up to three
#    words joined by spaces ("/Users/Jane Doe/..."); it is the segment that names
#    the user. The words hold no ":", ";", "(", ")", "," or ".", and a slash must
#    follow them, so the error text after a path that ends at a home directory
#    ("/var/home/jane: Is a directory", "/data/home/build is missing and/or
#    corrupt") is kept. Three short words and a slash right after a home
#    directory ("/Users/jane for read/write") still read as a name, which is the
#    safe way to be wrong.
# 3. Any other absolute path of >= 2 segments. Its segments stop at whitespace, so
#    the words after it ("...a.mp3: Invalid data", "for read/write") are kept. The
#    two-segment floor leaves a prose word with one slash ("and/or") alone.
_ABSOLUTE_PATH = re.compile(
    r"(?<=\")/[^\"\n]*/[^\"\n]*(?=\")"
    r"|(?<=')/[^'\n]*/[^'\n]*(?=')"
    r"|(?<=['\"])/[^'\"\n]*/[^'\"\n]*(?=['\"])"
    r"|(?:/System/Volumes/Data|/mnt/[A-Za-z]|/var)?/+(?:[Uu]sers|home)/+(?:\./+)*"
    r"[^\s'\"/:;(),.]+(?:[ \u00a0]+[^\s'\"/:;(),.]+){0,2}/[^\s'\"]+"
    r"|/[^\s'\"/]+(?:/[^\s'\"]+)+"
)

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

    @staticmethod
    def _rewrite_token(match: re.Match[str]) -> str:
        """Return an in-jail token's relative form, else the redaction marker."""
        rel = relativize_to_data_root(match.group())
        return _REDACTED if rel is None else str(rel.path)

    @staticmethod
    def _capped(text: str, cap: int) -> str:
        """Return *text* clipped to *cap* chars, noting how many were dropped."""
        if len(text) <= cap:
            return text
        dropped = len(text) - cap
        return f"{text[:cap]}… [+{dropped} chars]"

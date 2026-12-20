"""Tests for punt_vox.daemon.wire_text -- the free-form path-token sanitizer.

Player stderr, an ``OSError`` string, and a generation reason all embed absolute
host paths -- the home directory and the username inside it. ``SafeText`` scans a
free-form string for absolute-path tokens and rewrites each in place: an in-jail
path to its labeled relative form, an out-of-jail path to ``<path>``. These tests
pin that no absolute prefix, no ``/Users/`` prefix, and no host-binary path
survives, while non-path text is untouched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core import dirs, paths
from punt_vox.daemon.wire_text import SafeText


@pytest.fixture
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Point both data roots at isolated, resolved tmp directories."""
    state = (tmp_path / "state").resolve()
    output = (tmp_path / "output").resolve()
    state.mkdir()
    output.mkdir()
    monkeypatch.setattr(paths, "user_state_dir", lambda: state)
    monkeypatch.setattr(dirs, "default_output_dir", lambda: output)
    return state, output


class TestInJailTokens:
    """An in-jail path token is rewritten to its labeled relative form."""

    def test_state_path_token_relativized(self, roots: tuple[Path, Path]) -> None:
        state, _output = roots
        raw = f"[Errno 13] Permission denied: '{state / 'recordings' / 'foo.mp3'}'"
        safe = SafeText.of(raw).text
        assert "recordings/foo.mp3" in safe
        assert str(state) not in safe
        assert "/Users/" not in safe

    def test_output_path_token_relativized(self, roots: tuple[Path, Path]) -> None:
        _state, output = roots
        raw = f"cannot open {output / 'album-1' / 'part-2.mp3'} for playback"
        safe = SafeText.of(raw).text
        assert "album-1/part-2.mp3" in safe
        assert str(output) not in safe

    def test_no_absolute_prefix_survives(self, roots: tuple[Path, Path]) -> None:
        state, _output = roots
        raw = f"ffplay: {state / 'cache' / 'ab' / 'cd.mp3'}: No such file"
        safe = SafeText.of(raw).text
        assert "/" in safe  # the relative path keeps its inner separators
        assert not any(part.startswith(str(state)) for part in safe.split())

    @pytest.mark.parametrize(
        "tail",
        [
            "a.mp3 failed; see /home/jane/vox.log",
            "a.mp3' failed, also '/home/jane/x",
            "a.mp3 then /Users/Jane Doe/Music/b.mp3",
            "a b/x,/home/jane/y.mp3",
            "a b/x(/srv/data/y.mp3",
            "a b/x/home/jane/y.mp3",
        ],
    )
    def test_quoted_span_holding_a_host_path_is_redacted(
        self, roots: tuple[Path, Path], tail: str
    ) -> None:
        """An in-jail start does not carry a host path later in the span out."""
        state, _output = roots
        safe = SafeText.of(f'error: "{state}/{tail}" here').text
        assert safe == 'error: "<path>" here'
        bare = SafeText.of(f"error: {state}/{tail} here").text
        assert "jane" not in bare
        assert "/srv" not in bare

    def test_bare_in_jail_name_with_a_space_relativized(
        self, roots: tuple[Path, Path]
    ) -> None:
        state, _output = roots
        safe = SafeText.of(f"cannot open {state}/my album/x-1_b.mp3: busy").text
        assert safe == "cannot open my album/x-1_b.mp3: busy"

    def test_quoted_in_jail_name_with_a_space_relativized(
        self, roots: tuple[Path, Path]
    ) -> None:
        state, _output = roots
        safe = SafeText.of(f"cannot open '{state}/recordings/my song.mp3'").text
        assert safe == "cannot open 'recordings/my song.mp3'"


class TestOutOfJailTokens:
    """An out-of-jail path token is stripped to a redaction placeholder."""

    def test_home_path_redacted(self, roots: tuple[Path, Path]) -> None:
        raw = "spawn failed: /Users/someone/.local/bin/ffplay not found"
        safe = SafeText.of(raw).text
        assert "/Users/" not in safe
        assert "<path>" in safe
        assert "spawn failed:" in safe

    def test_host_binary_path_redacted(self, roots: tuple[Path, Path]) -> None:
        raw = "FileNotFoundError: [Errno 2] No such file: '/opt/homebrew/bin/afplay'"
        safe = SafeText.of(raw).text
        assert "/opt/homebrew/bin/afplay" not in safe
        assert "<path>" in safe

    def test_home_with_a_space_redacted_when_quoted(
        self, roots: tuple[Path, Path]
    ) -> None:
        """An ``OSError`` repr quotes the path; no word of the home dir survives."""
        raw = "[Errno 13] Permission denied: '/Users/Jane Doe/Music/vox/a.mp3'"
        assert SafeText.of(raw).text == "[Errno 13] Permission denied: '<path>'"

    def test_home_with_a_space_redacted_unquoted(
        self, roots: tuple[Path, Path]
    ) -> None:
        """Player stderr names the path bare; the prose after it is kept."""
        raw = "/Users/Jane Doe/Music/a.mp3: Invalid data found"
        assert SafeText.of(raw).text == "<path> Invalid data found"

    @pytest.mark.parametrize(
        "raw",
        [
            "cannot open file:///Users/someone/Music/a.mp3",
            "run `/Users/someone/.local/bin/ffplay` first",
            "<path=/Users/someone/x.mp3>",
            "{/Users/someone/x.mp3}",
            "</Users/someone/x.mp3>",
            "dir_/Users/someone/a",
            "x2/Users/someone/a.mp3",
            "café/Users/someone/a",
            "mpv;/home/someone/a.mp3",
            "pipe|/home/someone/a.mp3",
            "-/home/someone/a.mp3",
            "at/home/someone/a.mp3",
            "cannot open /Users//someone/a.mp3",
            "cannot open /home///someone//a.mp3",
            "/Users/Jane  someone/Music/a.mp3",
            "denied: '/Users/j/someone dir/a.mp3'",
        ],
    )
    def test_path_after_any_non_word_char_redacted(
        self, roots: tuple[Path, Path], raw: str
    ) -> None:
        """A path is redacted whatever precedes it, quoted or glued to a word."""
        assert "someone" not in SafeText.of(raw).text

    @pytest.mark.parametrize(
        "raw",
        [
            "/System/Volumes/Data/Users/Jane Doe/Music/a.mp3: No such file",
            "/mnt/c/Users/Jane Doe/Music/a.mp3: No such file",
            "/var/home/Jane Doe/Music/a.mp3: No such file",
            "/srv/x/Users/Jane Doe/Music/a.mp3: No such file",
            "/media/Jane Doe/a.mp3: No such file",
            "/Volumes/Jane Doe Drive/x/a.mp3: No such file",
            "/Users/Mary Ann Doe Smith/a.mp3: No such file",
            "/Users/J. R. Doe/a.mp3: No such file",
            "/home/build/Jane Doe/a.mp3: No such file",
            "/data/home/Jane Doe/Music/a.mp3: No such file",
            "/users/Jane Doe/Music/a.mp3: No such file",
            "/Users//Jane Doe/Music/a.mp3: No such file",
            "/Users/./Jane Doe/a.mp3: No such file",
            "/Users/Jane\u00a0Doe/Music/a.mp3: No such file",
        ],
    )
    def test_home_name_with_a_space_anywhere_in_the_path_redacted(
        self, roots: tuple[Path, Path], raw: str
    ) -> None:
        """A home directory deeper in the path, or oddly separated, still hides."""
        safe = SafeText.of(raw).text
        assert "Doe" not in safe
        assert safe.endswith("No such file")

    @pytest.mark.parametrize(
        ("raw", "safe"),
        [
            (
                "[Errno 2] No such file: b'/Users/Jane Doe/My Music/a.mp3'",
                "[Errno 2] No such file: b'<path>'",
            ),
            ("bad entry a'/x y/z' here", "bad entry a'<path>' here"),
            (
                '[Errno 2] No such file: "/home/Jane O\'Connor/My Music/a.mp3"',
                '[Errno 2] No such file: "<path>"',
            ),
            (
                "stat failed: '/Users/Ann \"AJ\" Lee/Music/a.mp3'",
                "stat failed: '<path>'",
            ),
            (
                "[Errno 2] No such file: b'/Volumes/My Drive/x y/a.mp3'",
                "[Errno 2] No such file: b'<path>'",
            ),
            ("cannot open rb'/srv/a b/c d.mp3'", "cannot open rb'<path>'"),
            ('opened r"/srv/a b/c d.mp3" ok', 'opened r"<path>" ok'),
        ],
    )
    def test_string_prefix_before_a_quote_still_opens_a_path(
        self, roots: tuple[Path, Path], raw: str, safe: str
    ) -> None:
        """A bytes or raw repr (b'...', rb'...') quotes its path like a str one."""
        assert SafeText.of(raw).text == safe


class TestNonPathText:
    """Non-path text -- and single-segment words with a slash -- pass through."""

    def test_plain_text_unchanged(self, roots: tuple[Path, Path]) -> None:
        raw = "player exited rc=1 (elapsed 0.050s)"
        assert SafeText.of(raw).text == raw

    def test_and_or_word_not_mangled(self, roots: tuple[Path, Path]) -> None:
        """A single-segment ``a/b`` word is not an absolute host path."""
        raw = "retry and/or give up after 3 attempts"
        assert SafeText.of(raw).text == raw

    def test_slashed_words_across_spaces_not_mangled(
        self, roots: tuple[Path, Path]
    ) -> None:
        """Words joined by a slash are not a path, even with another slash later."""
        raw = "retry and/or wait for the read/write lock"
        assert SafeText.of(raw).text == raw


class TestProseAfterAPath:
    """The prose after a bare path survives, slashed words included."""

    @pytest.mark.parametrize(
        ("raw", "safe"),
        [
            (
                "failed at /Users/jane/a.mp3, also the read/write lock",
                "failed at <path> also the read/write lock",
            ),
            (
                "/Users/Jane/Music/a.mp3: use read/write mode",
                "<path> use read/write mode",
            ),
            (
                (
                    "ls: cannot access /System/Volumes/Data/Users/jane: Operation not"
                    " permitted (TCC read/write)"
                ),
                "ls: cannot access <path> Operation not permitted (TCC read/write)",
            ),
            (
                "[Errno 13] Permission denied: /var/home/jane (check read/write bits)",
                "[Errno 13] Permission denied: <path> (check read/write bits)",
            ),
            (
                (
                    "mpv: /var/home/jane: Is a directory; expected a file or URL like"
                    " https://x/y"
                ),
                "mpv: <path> Is a directory; expected a file or URL like https:/<path>",
            ),
            (
                "ffplay: /srv/HOME/shared: No such file or directory, see docs/audio",
                "ffplay: <path> No such file or directory, see docs/audio",
            ),
            (
                "music dir /mnt/data/home/jane is full; free space then retry 3/12",
                "music dir <path> is full; free space then retry 3/12",
            ),
            (
                "/var/home/jane\tTab separated err/code",
                "<path>\tTab separated err/code",
            ),
            (
                "path /home/jane read-only; Track 3/12 failed",
                "path <path> read-only; Track 3/12 failed",
            ),
            (
                "GET /api/users/list failed for user bob in team/x",
                "GET <path> failed for user bob in team/x",
            ),
            (
                "/v1/users/me failed: quota exceeded for this key, retry later/never",
                "<path> failed: quota exceeded for this key, retry later/never",
            ),
        ],
    )
    def test_slashed_prose_after_a_path_kept(
        self, roots: tuple[Path, Path], raw: str, safe: str
    ) -> None:
        assert SafeText.of(raw).text == safe

    @pytest.mark.parametrize(
        ("raw", "safe"),
        [
            (
                "cannot open /tmp/x for read/write",
                "cannot open <path>",
            ),
            (
                "Permission denied: /var/log/a.log and/or retry",
                "Permission denied: <path> retry",
            ),
            (
                "voxd cannot open /opt/users/vox.sock for read/write",
                "voxd cannot open <path>",
            ),
            (
                "failed: /data/home/build is missing and/or corrupt",
                "failed: <path> corrupt",
            ),
            (
                "GET /api/users/list returned HTTP/1.1 403 Forbidden",
                "GET <path> 403 Forbidden",
            ),
            (
                "GET /api/users/list returned 404 and/or timed out",
                "GET <path> timed out",
            ),
        ],
    )
    def test_words_a_slash_follows_within_four_are_hidden(
        self, roots: tuple[Path, Path], raw: str, safe: str
    ) -> None:
        """Words a slash follows read as a spaced directory name and are hidden.

        A directory name may hold spaces ("/Volumes/My Drive/..."), and no pattern
        can tell it from prose followed by a slash, so this prose goes too: hiding
        words costs readability, a kept name leaks a user.
        """
        assert SafeText.of(raw).text == safe

    def test_home_segment_inside_a_route_over_redacts(
        self, roots: tuple[Path, Path]
    ) -> None:
        """A home segment deep in any path may be a home: hiding prose is safer."""
        raw = "GET /api/home/feed returned HTTP/1.1 500 Internal Error"
        assert SafeText.of(raw).text == "GET <path> 500 Internal Error"

    def test_in_jail_path_before_slashed_prose_relativized(
        self, roots: tuple[Path, Path]
    ) -> None:
        state, _output = roots
        raw = f"cannot open {state / 'recordings' / 'a.mp3'} for read/write"
        assert SafeText.of(raw).text == "cannot open recordings/a.mp3 for read/write"


class TestCap:
    """A runaway string is capped so it cannot bloat a reply."""

    def test_long_text_is_capped(self, roots: tuple[Path, Path]) -> None:
        raw = "x" * 5000
        safe = SafeText.of(raw).text
        assert len(safe) < 5000
        assert safe.startswith("x")

    def test_short_text_not_capped(self, roots: tuple[Path, Path]) -> None:
        raw = "short reason"
        assert SafeText.of(raw).text == raw


class TestRegexDosBounded:
    """A pathological many-segment input cannot hang the scan (input capped first)."""

    def test_long_many_segment_input_returns_fast(
        self, roots: tuple[Path, Path]
    ) -> None:
        """A 200k-char '/a/a/.../a X' string sanitizes in well under a second.

        The ``_ABSOLUTE_PATH`` pattern backtracks super-linearly, so scanning the
        raw input would take minutes; capping the input before the regex bounds
        the cost to ``cap`` chars regardless of the caller's input length.
        """
        import time

        raw = "/a" * 100_000 + " X"  # ~200k chars, one giant many-segment token
        start = time.monotonic()
        safe = SafeText.of(raw).text
        assert time.monotonic() - start < 1.0  # bounded, not O(n^2) on 200k chars
        assert len(safe) <= 2100  # capped, with room for the truncation suffix

    def test_capped_input_still_sanitizes(self, roots: tuple[Path, Path]) -> None:
        """Capping the input first does not defeat relativize/strip on what remains."""
        state, _output = roots
        rec = state / "recordings" / "foo.mp3"
        raw = f"denied: {rec} then " + "x" * 5000  # in-jail path within the first cap
        safe = SafeText.of(raw).text
        assert "recordings/foo.mp3" in safe
        assert str(state) not in safe

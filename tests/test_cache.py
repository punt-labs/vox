"""Tests for MP3 cache (src/punt_vox/daemon/quip_cache.py)."""

from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.daemon import quip_cache as cache
from punt_vox.daemon.quip_cache import (
    CacheInfo,
    CacheKey,
    cache_clear,
    cache_status,
)


def _fake_mp3(path: Path, size: int = 100) -> None:
    """Write a fake MP3 file with the given size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff" * size)


def test_concurrent_first_access_uses_one_cache_lock() -> None:
    owner = cache._CacheFiles  # pyright: ignore[reportPrivateUsage]
    constructing = Barrier(2)

    def allocate_lock() -> Lock:
        constructing.wait(timeout=5)
        return Lock()

    with (
        patch.object(owner, "_locks", {}),
        patch.object(cache, "Lock", allocate_lock),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        first = executor.submit(owner.lock)
        second = executor.submit(owner.lock)
        assert first.result(timeout=5) is second.result(timeout=5)


# ---------------------------------------------------------------------------
# CacheKey tests
# ---------------------------------------------------------------------------


class TestCacheKey:
    def test_deterministic(self) -> None:
        k1 = CacheKey(
            "hello", SynthesisSpec(voice="matilda", provider="elevenlabs")
        ).filename
        k2 = CacheKey(
            "hello", SynthesisSpec(voice="matilda", provider="elevenlabs")
        ).filename
        assert k1 == k2

    def test_ends_with_mp3(self) -> None:
        assert CacheKey(
            "text", SynthesisSpec(voice="voice", provider="provider")
        ).filename.endswith(".mp3")

    def test_hex_prefix_length(self) -> None:
        key = CacheKey(
            "text", SynthesisSpec(voice="voice", provider="provider")
        ).filename
        stem = key.removesuffix(".mp3")
        assert len(stem) == 32
        # All hex chars
        int(stem, 16)

    def test_different_text_different_key(self) -> None:
        assert (
            CacheKey("alpha", SynthesisSpec(voice="v", provider="p")).filename
            != CacheKey("bravo", SynthesisSpec(voice="v", provider="p")).filename
        )

    def test_different_voice_different_key(self) -> None:
        k1 = CacheKey("t", SynthesisSpec(voice="matilda", provider="p")).filename
        k2 = CacheKey("t", SynthesisSpec(voice="roger", provider="p")).filename
        assert k1 != k2

    def test_different_provider_different_key(self) -> None:
        k1 = CacheKey("t", SynthesisSpec(voice="v", provider="elevenlabs")).filename
        k2 = CacheKey("t", SynthesisSpec(voice="v", provider="polly")).filename
        assert k1 != k2

    def test_none_voice_and_provider(self) -> None:
        key = CacheKey("hello", SynthesisSpec(voice=None, provider=None)).filename
        assert key.endswith(".mp3")

    def test_separator_prevents_collision(self) -> None:
        # "ab" + "c" vs "a" + "bc" must differ
        assert (
            CacheKey("ab", SynthesisSpec(voice="c", provider="p")).filename
            != CacheKey("a", SynthesisSpec(voice="bc", provider="p")).filename
        )

    def test_legacy_cache_is_not_served(self, tmp_path: Path) -> None:
        text, voice, provider = "hello", "matilda", "elevenlabs"
        payload = f"{text}\0{voice}\0{provider}".encode()
        legacy_digest = hashlib.md5(
            payload,
            usedforsecurity=False,
        ).hexdigest()
        _fake_mp3(tmp_path / f"{legacy_digest}.mp3")
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert (
                CacheKey(text, SynthesisSpec(voice=voice, provider=provider)).lookup()
                is None
            )
        text2 = "greetings"
        legacy_digest_2 = hashlib.md5(
            f"{text2}\0\0".encode(),
            usedforsecurity=False,
        ).hexdigest()
        assert (
            CacheKey(text2, SynthesisSpec(voice=None, provider=None)).filename
            != f"{legacy_digest_2}.mp3"
        )

    def test_embedded_separator_is_unambiguous(self) -> None:
        assert (
            CacheKey("a\0b", SynthesisSpec(voice="c", provider="p")).filename
            != CacheKey("a", SynthesisSpec(voice="b\0c", provider="p")).filename
        )

    def test_cache_without_tail_fade_is_not_served(self, tmp_path: Path) -> None:
        key = CacheKey(
            "Hello there.",
            SynthesisSpec(voice="adam", provider="elevenlabs", model="eleven_v3"),
        )
        # The version-2 payload was flat: the text and every setting side by side.
        legacy = {
            "version": 2,
            "text": key.text,
            "voice": "adam",
            "provider": "elevenlabs",
            "rate": None,
            "model": "eleven_v3",
            "language": None,
            "tuning": asdict(key.spec.tuning),
        }
        payload = json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
        _fake_mp3(tmp_path / f"{digest}.mp3")
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert key.lookup() is None

    def test_unset_settings_differ_from_zero_and_false(self) -> None:
        key = CacheKey("hello", SynthesisSpec(voice=None, provider=None))
        assert (
            key.filename
            != CacheKey(
                "hello",
                SynthesisSpec(
                    voice=None, provider=None, tuning=VoiceTuning(stability=0.0)
                ),
            ).filename
        )
        assert (
            key.filename
            != CacheKey(
                "hello",
                SynthesisSpec(
                    voice=None, provider=None, tuning=VoiceTuning(speaker_boost=False)
                ),
            ).filename
        )

    def test_path_in(self, tmp_path: Path) -> None:
        key = CacheKey("hello", SynthesisSpec(voice="matilda", provider="elevenlabs"))
        result = key.path_in(tmp_path)
        assert result == tmp_path / key.filename
        assert result.parent == tmp_path


# ---------------------------------------------------------------------------
# CacheKey.lookup tests
# ---------------------------------------------------------------------------


class TestCacheGet:
    def test_miss_returns_none(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert (
                CacheKey(
                    "nonexistent", SynthesisSpec(voice=None, provider=None)
                ).lookup()
                is None
            )

    def test_hit_returns_path(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            key = CacheKey(
                "hello", SynthesisSpec(voice="matilda", provider="elevenlabs")
            )
            cached = tmp_path / key.filename
            _fake_mp3(cached)
            result = key.lookup()
            assert result is not None
            assert result == cached

    def test_hit_updates_mtime(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            key = CacheKey("hello", SynthesisSpec(voice=None, provider=None))
            cached = tmp_path / key.filename
            _fake_mp3(cached)
            # Set mtime to the past
            old_time = time.time() - 3600
            import os

            os.utime(cached, (old_time, old_time))
            old_mtime = cached.stat().st_mtime

            key.lookup()
            new_mtime = cached.stat().st_mtime
            assert new_mtime > old_mtime

    def test_empty_file_treated_as_miss(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            key = CacheKey("hello", SynthesisSpec(voice=None, provider=None))
            cached = tmp_path / key.filename
            cached.write_bytes(b"")
            assert key.lookup() is None
            # Empty file should be deleted
            assert not cached.exists()

    def test_entry_removed_during_lru_refresh_is_a_miss(self, tmp_path: Path) -> None:
        key = CacheKey("hello", SynthesisSpec(voice=None, provider=None))
        cached = key.path_in(tmp_path)
        _fake_mp3(cached)

        def remove_entry(path: Path, _times: object) -> None:
            path.unlink()
            raise FileNotFoundError

        with (
            patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path),
            patch("punt_vox.daemon.quip_cache.os.utime", side_effect=remove_entry),
        ):
            assert key.lookup() is None
        assert not cached.exists()


# ---------------------------------------------------------------------------
# CacheKey.store tests
# ---------------------------------------------------------------------------


class TestCachePut:
    def test_copies_file(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "cache"
        source = tmp_path / "source.mp3"
        _fake_mp3(source, size=200)

        key = CacheKey("hello", SynthesisSpec(voice="matilda", provider="elevenlabs"))
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir):
            result = key.store(source)

        assert result is not None
        assert result.exists()
        assert result.stat().st_size == 200
        assert result.parent == cache_dir

    def test_missing_source_returns_none(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "cache"
        source = tmp_path / "nonexistent.mp3"

        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir):
            assert (
                CacheKey("hello", SynthesisSpec(voice=None, provider=None)).store(
                    source
                )
                is None
            )

    def test_empty_source_returns_none(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "cache"
        source = tmp_path / "empty.mp3"
        source.write_bytes(b"")

        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir):
            assert (
                CacheKey("hello", SynthesisSpec(voice=None, provider=None)).store(
                    source
                )
                is None
            )

    def test_creates_cache_dir(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "new_cache_dir"
        source = tmp_path / "source.mp3"
        _fake_mp3(source)

        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir):
            result = CacheKey("hello", SynthesisSpec(voice=None, provider=None)).store(
                source
            )

        assert result is not None
        assert cache_dir.exists()

    def test_refuses_symlink_at_session_vibe_key(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        source = tmp_path / "source.mp3"
        target = tmp_path / "existing.mp3"
        _fake_mp3(source, size=200)
        _fake_mp3(target)
        key = CacheKey(
            "Hello.",
            SynthesisSpec(
                voice="matilda", provider="elevenlabs", vibe_tags="[whispers]"
            ),
        )
        destination = key.path_in(cache_dir)
        destination.symlink_to(target)

        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir):
            assert key.store(source) is None

        assert destination.is_symlink()
        assert target.read_bytes() == b"\xff" * 100


# ---------------------------------------------------------------------------
# eviction tests
# ---------------------------------------------------------------------------


class TestEviction:
    def test_evicts_oldest_when_over_max(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir(parents=True)
        source = tmp_path / "source.mp3"
        _fake_mp3(source)

        with (
            patch("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir),
            patch("punt_vox.daemon.quip_cache.MAX_ENTRIES", 3),
        ):
            # Fill cache with 3 entries
            for i in range(3):
                f = cache_dir / f"existing_{i:04d}.mp3"
                _fake_mp3(f)
                # Stagger mtimes so eviction order is deterministic
                import os

                os.utime(f, (1000 + i, 1000 + i))

            # Adding one more should evict the oldest
            CacheKey("new_entry", SynthesisSpec(voice=None, provider=None)).store(
                source
            )

            mp3s = list(cache_dir.glob("*.mp3"))
            assert len(mp3s) <= 3
            # The oldest file (existing_0000) should be gone
            assert not (cache_dir / "existing_0000.mp3").exists()


# ---------------------------------------------------------------------------
# cache_clear tests
# ---------------------------------------------------------------------------


class TestCacheClear:
    def test_clear_returns_count(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            for i in range(5):
                _fake_mp3(tmp_path / f"file_{i}.mp3")
            count = cache_clear()
            assert count == 5

    def test_clear_deletes_files(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            for i in range(3):
                _fake_mp3(tmp_path / f"file_{i}.mp3")
            cache_clear()
            assert list(tmp_path.glob("*.mp3")) == []

    def test_clear_includes_tmp_files(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            _fake_mp3(tmp_path / "file.mp3")
            (tmp_path / "orphan.tmp").write_bytes(b"\x00" * 10)
            count = cache_clear()
            assert count == 2
            assert list(tmp_path.glob("*.mp3")) == []
            assert list(tmp_path.glob("*.tmp")) == []

    def test_clear_empty_cache(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert cache_clear() == 0

    def test_clear_nonexistent_dir(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "nope"
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", nonexistent):
            assert cache_clear() == 0


# ---------------------------------------------------------------------------
# cache_status tests
# ---------------------------------------------------------------------------


class TestCacheStatus:
    def test_status_empty(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            info = cache_status()
            assert info.entries == 0
            assert info.size_bytes == 0
            assert info.path == tmp_path

    def test_status_with_files(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            _fake_mp3(tmp_path / "a.mp3", size=100)
            _fake_mp3(tmp_path / "b.mp3", size=200)
            info = cache_status()
            assert info.entries == 2
            assert info.size_bytes == 300
            assert isinstance(info, CacheInfo)

    def test_status_includes_tmp_files(self, tmp_path: Path) -> None:
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            _fake_mp3(tmp_path / "a.mp3", size=100)
            (tmp_path / "orphan.tmp").write_bytes(b"\x00" * 50)
            info = cache_status()
            assert info.entries == 2
            assert info.size_bytes == 150

    def test_status_nonexistent_dir(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "nope"
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", nonexistent):
            info = cache_status()
            assert info.entries == 0
            assert info.size_bytes == 0

"""Tests for SessionConfig seeding and its validated setters."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.mcp.session_config import SessionConfig

if TYPE_CHECKING:
    from pathlib import Path


def _seed(config_dir: Path, durable: str, local: str = "") -> Path:
    """Write *durable* to ``vox.md`` and *local* to ``vox.local.md`` frontmatter."""
    (config_dir / "vox.md").write_text(f"---\n{durable}---\n")
    (config_dir / "vox.local.md").write_text(f"---\n{local}---\n")
    return config_dir


class TestFromConfig:
    """``SessionConfig.from_config`` seeds a session from both settings files."""

    def test_seeds_every_field_from_both_files(self, tmp_path: Path) -> None:
        config_dir = _seed(
            tmp_path,
            'notify: "c"\nspeak: "y"\nvoice: "roger"\nprovider: "elevenlabs"\n'
            'model: "eleven_v3"\n',
            'vibe_mode: "manual"\nvibe: "calm"\nvibe_tags: "[calm]"\n',
        )

        session = SessionConfig.from_config(config_dir)

        assert (
            session.notify,
            session.speak,
            session.voice,
            session.provider,
            session.model,
            session.vibe_mode,
            session.vibe,
            session.vibe_tags,
        ) == ("c", "y", "roger", "elevenlabs", "eleven_v3", "manual", "calm", "[calm]")

    def test_a_written_speak_marks_the_choice_explicit(self, tmp_path: Path) -> None:
        session = SessionConfig.from_config(_seed(tmp_path, 'speak: "n"\n'))

        assert session.speak_explicit is True

    def test_an_absent_speak_is_not_explicit(self, tmp_path: Path) -> None:
        session = SessionConfig.from_config(_seed(tmp_path, 'notify: "y"\n'))

        assert session.speak_explicit is False

    def test_each_seeded_session_gets_its_own_id(self, tmp_path: Path) -> None:
        config_dir = _seed(tmp_path, 'notify: "y"\n')

        first = SessionConfig.from_config(config_dir)
        second = SessionConfig.from_config(config_dir)

        assert first.session_id != second.session_id


class TestSetSpeak:
    """``set_speak`` validates the mode and records whether the user chose it."""

    def test_an_implicit_set_leaves_the_choice_unmarked(self) -> None:
        session = SessionConfig()

        session.set_speak("y", explicit=False)

        assert (session.speak, session.speak_explicit) == ("y", False)

    def test_an_unknown_mode_is_refused_and_the_mode_kept(self) -> None:
        session = SessionConfig(_speak="n")

        with pytest.raises(ValueError, match="invalid speak mode: 'loud'"):
            session.set_speak("loud")

        assert (session.speak, session.speak_explicit) == ("n", False)


class TestSetNotify:
    """``set_notify`` stores a valid mode."""

    @pytest.mark.parametrize("mode", ["y", "n", "c"])
    def test_a_valid_mode_is_stored(self, mode: str) -> None:
        session = SessionConfig()

        session.set_notify(mode)

        assert session.notify == mode

    def test_an_unknown_mode_leaves_notify_unchanged(self) -> None:
        session = SessionConfig(_notify="c")

        with pytest.raises(ValueError, match="invalid notify mode"):
            session.set_notify("always")

        assert session.notify == "c"


class TestSetVibe:
    """``set_vibe`` updates only the parts it is given."""

    def test_tags_only_keeps_the_mood(self) -> None:
        session = SessionConfig(_vibe="calm")

        session.set_vibe(tags="[warm]")

        assert (session.vibe, session.vibe_tags) == ("calm", "[warm]")

    def test_neither_part_changes_nothing(self) -> None:
        session = SessionConfig(_vibe="calm", _vibe_tags="[calm]")

        session.set_vibe()

        assert (session.vibe, session.vibe_tags) == ("calm", "[calm]")


class TestSummarySentence:
    """``summary_sentence`` names an unset voice in words."""

    def test_an_unset_voice_reads_as_the_default_voice(self) -> None:
        session = SessionConfig(_notify="y", _speak="y", _vibe_mode="off")

        assert session.summary_sentence() == "ready -- default voice, spoken, off vibe"

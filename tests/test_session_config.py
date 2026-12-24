"""Tests for SessionConfig seeding and its validated setters."""

from __future__ import annotations

from typing import TYPE_CHECKING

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
            'notify: "c"\nspeak: "y"\n',
            'vibe_mode: "manual"\nvibe: "calm"\nvibe_tags: "[calm]"\n',
        )

        session = SessionConfig.from_config(config_dir)

        assert (
            session.notify,
            session.speak,
            session.vibe_mode,
            session.vibe,
            session.vibe_tags,
        ) == ("c", "y", "manual", "calm", "[calm]")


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

"""The file ports of enablement, driven through the adapters that implement them.

Each test holds the adapter by its port type, so the type checkers prove the
adapter satisfies the port and the run proves the port's contract holds.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport
from punt_vox.plugins.claude_code.settings_registration import SettingsRegistration
from punt_vox.setup.deposited_files import VoxMarker

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.setup.enablement_files import ImportHost, Marker, SettingsFile


def test_a_marker_is_written_seen_and_removed(tmp_path: Path) -> None:
    marker: Marker = VoxMarker(tmp_path / "vox" / "enabled", tmp_path)

    marker.refuse_unwritable()
    marker.write()
    assert marker.is_present()
    marker.remove()
    marker.remove()

    assert not marker.is_present()
    assert marker.path == tmp_path / "vox" / "enabled"


def test_an_import_host_registers_once_and_prunes(tmp_path: Path) -> None:
    host: ImportHost = ClaudeMdImport(tmp_path / "CLAUDE.md", "@guide.md")

    assert host.register() is True
    assert host.register() is False
    assert host.audit() == 1
    assert host.prune() is True

    assert host.audit() == 0
    assert host.import_line == "@guide.md"


def test_a_settings_file_registers_and_removes_its_rules(tmp_path: Path) -> None:
    rules = {"allow": ("Bash(vox:*)",)}
    settings: SettingsFile = SettingsRegistration(tmp_path / "settings.json", rules)

    settings.refuse_unregistrable()
    assert settings.register() is True
    written = json.loads(settings.path.read_text(encoding="utf-8"))
    assert written["permissions"]["allow"] == ["Bash(vox:*)"]
    assert settings.deregister() is True

    assert settings.rules == rules

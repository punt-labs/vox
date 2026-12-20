"""Tests for punt_vox.setup.doctor_desktop.DesktopCheck.

``tests/test_doctor.py`` drives the same verdicts through
``DoctorCheck.check_claude_desktop``; these pin the extracted class's own
boundary cases: a config whose top level is not an object, and one that is
not UTF-8, both read as "could not read", never as a crash or a false
"not registered".
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from punt_vox.setup.desktop_install import DesktopInstaller
from punt_vox.setup.doctor_desktop import DesktopCheck

if TYPE_CHECKING:
    from pathlib import Path


def _run_against(config: Path) -> list[str]:
    return [result.message for result in DesktopCheck(lambda: config).run()]


def test_a_config_whose_top_level_is_a_list_could_not_be_read(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.json"
    config.write_text('["vox"]', encoding="utf-8")
    assert _run_against(config) == [
        "Claude Desktop config: present",
        "Claude Desktop MCP: could not read config",
    ]


def test_a_config_that_is_not_utf8_could_not_be_read(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_bytes(b"\xff\xfe{}")
    assert _run_against(config)[1] == "Claude Desktop MCP: could not read config"


def test_a_missing_config_is_two_optional_rows(tmp_path: Path) -> None:
    absent = tmp_path / "absent.json"
    results = DesktopCheck(lambda: absent).run()
    assert [r.required for r in results] == [False, False]
    assert results[1].message.endswith("(run 'vox desktop install')")


def test_a_locator_that_refuses_is_one_optional_row() -> None:
    def refuse() -> Path:
        msg = "no verified location on this platform"
        raise ValueError(msg)

    results = DesktopCheck(refuse).run()
    assert [(r.message, r.required) for r in results] == [
        ("Claude Desktop: no verified location on this platform", False)
    ]


def test_the_installer_checks_the_config_at_its_own_location(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text('{"mcpServers": {"vox": {}}}', encoding="utf-8")
    with patch.object(DesktopInstaller, "config_path", return_value=config):
        results = DesktopInstaller.check().run()
    assert results[1].message == "Claude Desktop MCP: registered"

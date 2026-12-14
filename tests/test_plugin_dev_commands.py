"""Every plugin command and skill has a -dev copy that calls the dev plugin's tools.

The working tree's plugin is named ``vox-dev`` so it loads beside the installed
``vox`` plugin, and Claude Code names a plugin's MCP tools after the plugin.
A command in the dev plugin that lists ``mcp__plugin_vox_mic__*`` tools is
allowed the installed plugin's tools, not the working tree's. The punt-kit
plugin standard ("Dev/Prod Namespace Isolation") and DESIGN.md therefore keep
a ``*-dev`` copy of each command and skill that names the ``vox-dev`` tools;
``scripts/release-plugin.sh`` deletes those copies for the tag and
``scripts/restore-dev-plugin.sh`` brings them back.

A dev command must also run the dev copy of a skill: ``/music on`` hands the
``music`` call to the ``music-create`` skill, and the skill holds the tool
grant. Each copy is its source with only the tool namespace, the skill names
and (for a skill) its own name changed, so a copy never drifts from the
command it stands in for. Regenerate a copy by applying the same
substitutions to its source.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_PLUGIN = Path(__file__).parent.parent / "plugin"
_COMMANDS = _PLUGIN / "commands"
_SKILLS = _PLUGIN / "skills"
_PROD_TOOLS = "mcp__plugin_vox_mic__"
_DEV_TOOLS = "mcp__plugin_vox-dev_mic__"

_PROD_COMMANDS = sorted(
    p for p in _COMMANDS.glob("*.md") if not p.stem.endswith("-dev")
)
_PROD_SKILLS = sorted(
    p for p in _SKILLS.iterdir() if p.is_dir() and not p.name.endswith("-dev")
)


def _dev_text(source: str) -> str:
    text = source.replace(_PROD_TOOLS, _DEV_TOOLS)
    for skill in _PROD_SKILLS:
        text = text.replace(f"`{skill.name}`", f"`{skill.name}-dev`")
    return text


def test_the_plugin_has_commands_and_skills_to_check() -> None:
    assert _PROD_COMMANDS
    assert _PROD_SKILLS


@pytest.mark.parametrize("command", _PROD_COMMANDS, ids=lambda p: p.stem)
def test_each_command_has_a_dev_copy_naming_the_dev_tools(command: Path) -> None:
    copy = command.with_name(f"{command.stem}-dev.md")
    assert copy.is_file(), f"{copy.name} is missing"
    assert copy.read_text() == _dev_text(command.read_text())


@pytest.mark.parametrize("skill", _PROD_SKILLS, ids=lambda p: p.name)
def test_each_skill_has_a_dev_copy_naming_the_dev_tools(skill: Path) -> None:
    copy = skill.with_name(f"{skill.name}-dev") / "SKILL.md"
    assert copy.is_file(), f"{copy.parent.name}/SKILL.md is missing"
    expected = _dev_text(
        (skill / "SKILL.md")
        .read_text()
        .replace(f"name: {skill.name}\n", f"name: {skill.name}-dev\n", 1)
    )
    assert copy.read_text() == expected


def test_every_dev_copy_has_a_source() -> None:
    """A copy whose command or skill was removed would linger as a stale command."""
    commands = {p.name for p in _COMMANDS.glob("*-dev.md")}
    skills = {p.name for p in _SKILLS.glob("*-dev") if p.is_dir()}
    assert commands == {f"{p.stem}-dev.md" for p in _PROD_COMMANDS}
    assert skills == {f"{p.name}-dev" for p in _PROD_SKILLS}


def test_no_dev_copy_names_a_production_tool_or_skill() -> None:
    copies = [*_COMMANDS.glob("*-dev.md"), *_SKILLS.glob("*-dev/SKILL.md")]
    assert copies
    production = [_PROD_TOOLS, *(f"`{skill.name}`" for skill in _PROD_SKILLS)]
    offenders = [
        f"{p.name}: {name}"
        for p in copies
        for name in production
        if name in p.read_text()
    ]
    assert offenders == []

"""What the shipped commands, skills and guides call the music commands.

An agent runs exactly what these documents name, so a verb or a tool that does
not exist fails at the user. Each one must name only the commands of the CLI and
the tools of the ``mic`` server.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

from punt_vox.core.usage import McpTool

_REPO = Path(__file__).resolve().parent.parent
_PLUGIN = _REPO / "plugin"
_VERBS: Final = frozenset(
    tool.value.removeprefix("music_")
    for tool in McpTool
    if tool.value.startswith("music_")
)
_DOCS = (
    *sorted((_PLUGIN / "commands").glob("*.md")),
    *sorted((_PLUGIN / "skills").glob("*/SKILL.md")),
    _REPO / "src" / "punt_vox" / "assets" / "agent-guide.md",
    _REPO / ".punt-labs" / "vox" / "CLAUDE.md",
    _REPO / "README.md",
    _REPO / "TESTING.md",
    _REPO / "docs" / "testing" / "manual-tests.md",
)
# A command as it is typed: ``vox music play``, ``/vox:music play``. The verb may
# be several, joined by ``|``. "The vox music commands" is prose, not a command.
_TYPED = re.compile(
    r"(?:\bvox |(?<!\w)/(?:vox:)?)music (?!(?:sub)?commands?\b)([a-z][a-z|]*)"
)
_TOOL = re.compile(r"mcp__plugin_vox(?:-dev)?_mic__(\w+)")
_ONE_TOOL = re.compile(r"mic:music\b(?!_)|\bmusic\(subcommand|`music on`|`music new`")


def _name(doc: Path) -> str:
    return str(doc.relative_to(_REPO))


@pytest.mark.parametrize("doc", _DOCS, ids=_name)
def test_every_typed_verb_exists(doc: Path) -> None:
    typed = {
        verb
        for verbs in _TYPED.findall(doc.read_text(encoding="utf-8"))
        for verb in verbs.split("|")
        if verb
    }
    assert typed <= _VERBS


@pytest.mark.parametrize("doc", _DOCS, ids=_name)
def test_every_named_tool_exists(doc: Path) -> None:
    named = set(_TOOL.findall(doc.read_text(encoding="utf-8")))
    assert named <= {tool.value for tool in McpTool}


@pytest.mark.parametrize("doc", _DOCS, ids=_name)
def test_no_doc_names_one_tool_for_every_verb(doc: Path) -> None:
    assert _ONE_TOOL.findall(doc.read_text(encoding="utf-8")) == []


def test_the_command_may_call_every_music_tool() -> None:
    text = (_PLUGIN / "commands" / "music.md").read_text(encoding="utf-8")
    allowed = set(_TOOL.findall(text.split("---")[1]))
    assert {f"music_{verb}" for verb in _VERBS} <= allowed


def test_the_guide_describes_every_music_tool() -> None:
    guide = _REPO / "src" / "punt_vox" / "assets" / "agent-guide.md"
    described = set(re.findall(r"`mic:music_(\w+)", guide.read_text(encoding="utf-8")))
    assert described == _VERBS

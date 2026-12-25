"""FastMCP server for punt-vox -- mic API.

Thin client of the voxd audio daemon, which holds every setting: nothing a
session chose is kept here. Requests go to voxd over WebSocket via VoxClient.
This module builds the FastMCP app, wires each tool to the calling session and
the daemon, and registers it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from fastmcp import FastMCP

from punt_vox import __version__
from punt_vox.client.catalog_gateway import ClientCatalogGateway
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.dirs import find_repo_root
from punt_vox.core.logging_config import configure_client_logging
from punt_vox.core.usage import McpTool
from punt_vox.mcp.audio_tools import RecArgs, RecTool
from punt_vox.mcp.call_gate import MicCallGate
from punt_vox.mcp.caller_settings import CallerSettings
from punt_vox.mcp.enablement import EnablementTool
from punt_vox.mcp.flat_tool import FlatTool
from punt_vox.mcp.modes import ModeTools
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_tool import MusicTool
from punt_vox.mcp.status import StatusTool
from punt_vox.mcp.switches import ModelTool, ProviderTool, VoiceTool
from punt_vox.mcp.unmute_tool import UnmuteArgs, UnmuteTool
from punt_vox.mcp.vibe_tool import VibeMcpTool
from punt_vox.setup.installer_registry import InstallerRegistry

if TYPE_CHECKING:  # annotation-only -- kept off the runtime import graph (PY-TS-7)
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.program_gateway import ProgramGateway

logger = logging.getLogger(__name__)


# The calling session's settings, read from voxd on every call. Its caller is the
# first middleware, so the call gate and the tools never see that argument.
_caller_settings = CallerSettings.for_server(
    lambda request: _voxd_client().session_view(request)
)

mcp = FastMCP(
    "mic",
    instructions=(
        "Vox is a text-to-speech engine. Use these tools to speak text aloud "
        "and generate audio files.\n\n"
        "When a stop hook blocks with a \u266a phrase, write 1-2 sentences "
        "summarizing what you completed and call the unmute tool with "
        "ephemeral=true. Mood tags are pre-resolved in config \u2014 do not "
        "pass vibe_tags. No other output.\n\n"
        "Do NOT read or edit the content of .punt-labs/vox/vox.md or "
        "vox.local.md with Read, Write, Edit, or shell commands; use MCP tools "
        "or hook context. Read-only git (status, diff) is fine. The one "
        "sanctioned rewrite: when punt release run preflight reports vox.md dirty, "
        "run git stash push -- .punt-labs/vox/vox.md, release, then git stash "
        "pop --index, with vox sessions stopped first."
    ),
    version=__version__,
    middleware=[_caller_settings.caller, MicCallGate(_caller_settings.caller)],
)

# The genre playing now. The music tools keep it current on every playback
# change (play, stop) so the vibe hint never names a stale style (the daemon
# status deliberately omits subject data).
_music_pref = VibeMcpTool.preference()

# The daemon client factory; tests replace it with one returning a mock.
_voxd_client: Callable[[], VoxClientSync] = VoxClientSync


# The daemon-facing seam the music/status tools drive. A module-level value (not
# a factory) so it adds no procedural surface; tests replace it with an in-memory
# FakeProgramGateway. Its driver opens a fresh connection per call, so no session
# or owner travels with a command.
_program_tools: ProgramGateway = ClientProgramGateway.to_daemon()


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------

# Every tool reads the module values above through call-time closures, so a test
# that replaces one is honoured on the next call.
_unmute_tool = UnmuteTool(_caller_settings, lambda: _voxd_client())

# The single `rec` tool: one subcommand-dispatched verb (new/list/play/get/
# remove). The daemon still owns containment and audit -- the tool is a thin
# caller; the classes live in mcp/audio_tools.py. The `MicCallGate` middleware
# names each call.
_rec_tool = RecTool(lambda: _voxd_client(), _caller_settings)

# The one way settings changes reach the daemon, shared by the mode and vibe
# tools: it holds the changes voxd has not taken yet, in the order they were
# made.
_settings = SettingsExchange.over(
    lambda: _voxd_client(), lambda: _caller_settings.caller.directory
)

_vibe_tool = VibeMcpTool(
    _caller_settings,
    _settings,
    lambda: _program_tools,
    lambda: _music_pref,
)


# The single `music` tool: one subcommand-dispatched verb (on/off/play/next/
# list/new/get/remove); the classes live in mcp/music_tool.py.
def _catalog_gateway() -> CatalogGateway:
    """Build the production catalog gateway -- a fresh WebSocket client per call."""
    return ClientCatalogGateway(VoxClientSync())


_music_tool = MusicTool(
    lambda: _program_tools,
    _catalog_gateway,
    lambda: _music_pref,
)

# The repo enable/disable tool: one action-dispatched verb writing the same
# `.punt-labs/vox/enabled` marker `vox enable` writes, so both surfaces agree
# (tool-enable-disable.md 2.14). Repo file operations, not daemon-owned state.
# The installers arrive from `vox mcp` in run_server(); until then the registry
# is empty, so a call made before start-up answers an error naming the missing
# installer and writes nothing -- it never enables half of vox.
_installers = InstallerRegistry()
_enablement_tool = EnablementTool.working_in(
    lambda: _caller_settings.caller.directory, lambda: _installers
)


# The three switch tools -- one MCP tool per engine capability (§4a). Each is a
# thin client of the daemon's ``select_voice`` RPC and holds call-time providers
# so a test patching the server's module globals is honoured on the next call.
# ``mic:voice`` lists voices when called without an argument.


def _caller_repo() -> Path | None:
    """Return the repo the calling session works in; ``None`` outside one."""
    return find_repo_root(_caller_settings.caller.directory)


_model_tool = ModelTool(lambda: _voxd_client(), _caller_repo)
_provider_tool = ProviderTool(lambda: _voxd_client(), _caller_repo)
_voice_tool = VoiceTool(lambda: _voxd_client(), _caller_repo)


# The two mode tools. Like the switch tools they are thin clients of the daemon
# (its ``session_settings`` RPC) holding call-time providers, so a fault is an
# error envelope and a notice the write raised rides the reply; the class lives
# in mcp/modes.py.
_mode_tools = ModeTools(_settings)
notify = _mode_tools.notify
speak = _mode_tools.speak


# The status tool reads the program gateway and the daemon client through
# call-time providers, so a replaced module value is honoured on the next call;
# the class lives in mcp/status.py.
_status_tool = StatusTool(
    _caller_settings,
    lambda: _program_tools,
    lambda: _voxd_client(),
    lambda: _music_pref,
)
status = _status_tool.status


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

# Each tool's whole docstring is its description. Left to choose, FastMCP keeps
# only the text before the Args section; the Returns, Raises and Example sections
# tell the calling agent what a reply carries and how to shape a segment list, so
# the docstring is passed whole. FastMCP still parses the Args section, so each
# parameter's entry there also becomes its description in the input schema.
_TOOLS: tuple[tuple[McpTool, Callable[..., str]], ...] = (
    (
        McpTool.unmute,
        FlatTool(
            UnmuteArgs,
            _unmute_tool.dispatch,
            UnmuteArgs.TOOL_DESCRIPTION,
            McpTool.unmute.value,
        ).function(),
    ),
    (
        McpTool.rec,
        FlatTool(
            RecArgs, _rec_tool.dispatch, RecArgs.TOOL_DESCRIPTION, McpTool.rec.value
        ).function(),
    ),
    (McpTool.vibe, _vibe_tool.vibe),
    (
        McpTool.music,
        FlatTool(
            MusicArgs,
            _music_tool.dispatch,
            MusicArgs.TOOL_DESCRIPTION,
            McpTool.music.value,
        ).function(),
    ),
    (McpTool.enablement, _enablement_tool.dispatch),
    (McpTool.model, _model_tool.dispatch),
    (McpTool.provider, _provider_tool.dispatch),
    (McpTool.voice, _voice_tool.dispatch),
    (McpTool.notify, notify),
    (McpTool.speak, speak),
    (McpTool.status, status),
)
for _tool, _fn in _TOOLS:
    mcp.tool(_fn, name=_tool.value, description=_fn.__doc__)


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------


def run_server(installers: InstallerRegistry, *, sessionless: bool) -> None:
    """Run the MCP server with stdio transport.

    *installers* is the registry ``vox`` filled; ``mic:enablement`` looks the
    AI tool's installer up in it. *sessionless* is for an app, such as Claude
    Desktop, whose calls name no session.
    """
    global _installers

    _installers = installers
    configure_client_logging(role="mcp")
    logger.info("Starting vox MCP server (mic)")

    _caller_settings.caller.serve(sessionless=sessionless)
    mcp.run(transport="stdio")

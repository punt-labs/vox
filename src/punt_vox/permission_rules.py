"""The permission rules ``vox enable`` grants in a repo's ``.claude/settings.json``.

Pure data, kept apart from the settings-file mechanics in
:mod:`punt_vox.settings_registration`.
"""

from __future__ import annotations

from types import MappingProxyType

__all__ = ["VOX_RULES"]

# Broad allow per surface with exact ask carve-outs (permissions.md § 6): ask
# beats allow, so the verbs that install software, change enablement or start
# an MCP server keep prompting while new safe commands, MCP tools and skills
# work without a rule update. The MCP enablement tool changes enablement just
# as the CLI verbs do, so it prompts too. The daemon's mutating verbs (install,
# uninstall, start, stop, restart) prompt as well, since they change the service
# and rotate stored provider keys; ``vox daemon status`` is read-only and runs
# unprompted, as do the cache and the music and rec remove verbs. A global option
# before the verb runs under the broad allow: the ask tier is a safety net, not a
# security boundary.
VOX_RULES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "allow": ("Bash(vox:*)", "mcp__plugin_vox_mic__*", "Skill(vox:*)"),
        "ask": (
            *(
                f"Bash(vox {verb}:*)"
                for verb in (
                    "install",
                    "uninstall",
                    "enable",
                    "disable",
                    "mcp",
                    "desktop",
                    "daemon install",
                    "daemon uninstall",
                    "daemon start",
                    "daemon stop",
                    "daemon restart",
                )
            ),
            "mcp__plugin_vox_mic__enablement",
        ),
    }
)

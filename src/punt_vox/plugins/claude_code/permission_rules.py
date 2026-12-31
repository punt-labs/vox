"""The permission rules ``vox enable`` grants in a repo's ``.claude/settings.json``.

Pure data, kept apart from the settings-file mechanics in
:mod:`punt_vox.plugins.claude_code.settings_registration`.
"""

from __future__ import annotations

from types import MappingProxyType

__all__ = ["VOX_RETIRED_RULES", "VOX_RULES"]

# Broad allow per surface with exact ask carve-outs (permissions.md § 6): ask
# beats allow, so the verbs that install software or start an MCP server, and
# ``disable --purge``, which deletes data, keep prompting while new safe
# commands, MCP tools and skills work without a rule update. Turning vox on or
# off never prompts (permissions.md PERM-14). The daemon, the cache and the
# music and rec remove verbs run unprompted. A global option before the verb
# runs under the broad allow: the ask tier is a safety net, not a security
# boundary.
VOX_RULES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "allow": ("Bash(vox:*)", "mcp__plugin_vox_mic__*", "Skill(vox:*)"),
        "ask": (
            *(
                f"Bash(vox {verb}:*)"
                for verb in ("install", "uninstall", "mcp", "desktop")
            ),
            "Bash(vox disable *--purge*)",
        ),
    }
)

# Rules vox wrote into a settings file and no longer grants. Enable and disable
# both remove them by exact value, so a repository does not keep prompting.
VOX_RETIRED_RULES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "ask": (
            "Bash(vox -*)",
            "Bash(vox cache:*)",
            "Bash(vox daemon:*)",
            "Bash(vox disable:*)",
            "Bash(vox enable:*)",
            "mcp__plugin_vox_mic__enablement",
        ),
    }
)

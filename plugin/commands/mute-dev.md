---
description: "Turn Voice off (chimes still play)"
allowed-tools: ["mcp__plugin_vox-dev_mic__speak"]
---

# /mute command

Turn Voice off: notifications are no longer spoken. Chimes still play on task completion and permission prompts.

## Implementation

Call the `speak` MCP tool with `mode="n"`. Then reply with one of these (pick at random, don't repeat the last one used):

- "OK, I'll zip it."
- "Going silent."
- "Lips sealed."
- "Say no more."
- "Just chimes from here, got it."
- "Muting the commentary."
- "Read you loud and clear. Well — just clear."
